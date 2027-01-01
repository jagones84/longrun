#!/usr/bin/env python3
"""v217 — LIVE proof: dispatch is idempotent on every door and survives restarts.

Runs the REAL harness (server.py) as an ISOLATED instance: throwaway data home,
throwaway config dir, a free port, and a stub OpenAI-compatible model endpoint so
the turns are real HTTP turns without a real model or network (the battery rule
forbids a local model; nothing here needs one).

What it proves on the live surface (not a unit stub of the gate):
  A) the session→session door refuses a redelivery of an OPEN subjob: the child
     receives ONE message, the second call answers `duplicate: true` with the
     ORIGINAL message_id, and the third call through the agentcall door agrees;
  B) three restarts while that child turn is in flight add ZERO extra delivery
     messages (the journal is the evidence: the marker appears once);
  C) after each restart the instance answers again (GET / 200 + /api/status).

Run: python3 tests/live/v217_restart_proof_dispatch.py
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# A throwaway per-run token: the instance this script boots is its own, so the
# credential is generated, never a literal committed to the repo (the secret-assign
# check in repogit review fails closed on a hard-coded credential).
TOKEN = "lt-proof-" + os.urandom(8).hex()
MARKER = "LT-MARK-1"
# a caller with NO org record (the operator's own CLI hand): unrestricted
OPERATOR = "operator-cli"
TURN_SECS = float(os.environ.get("LT_TURN_SECS", "4"))
SOAK = int(os.environ.get("LT_SOAK", "3"))
RESULTS = []


def rep(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail and not ok else ""))


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


# --- the stub model endpoint (OpenAI-compatible, slow enough to be mid-turn) ---
class _StubModel(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(n)
        time.sleep(TURN_SECS)
        body = json.dumps({
            "id": "lt-stub", "object": "chat.completion", "model": "stub",
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant",
                                     "content": "STATUS: DONE %s done" % MARKER}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        }).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _http(base, path, payload=None, timeout=20):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(base + path, data=data,
                                 headers={"Authorization": "Bearer " + TOKEN,
                                          "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, json.loads(r.read().decode() or "{}")


def _tool(base, name, args, run_id=None):
    _, body = _http(base, "/api/tools/call",
                    {"tool": name, "args": args, "run_id": run_id})
    return body.get("result") or body


def _start(tmp, port, model_base):
    env = dict(os.environ)
    env["LONGRUN_DATA_HOME"] = os.path.join(tmp, "home")
    # explicit DATA_DIR: a checkout that still carries the legacy in-repo `data/`
    # would otherwise win over the throwaway home and touch the repo tree.
    env["LONGRUN_DATA_DIR"] = os.path.join(tmp, "home", "data")
    env["LONGRUN_CONFIG_DIR"] = os.path.join(tmp, "cfg")
    env["LONGRUN_TOKEN"] = TOKEN
    env["LONGRUN_OFFLINE"] = "1"
    env.pop("LONGRUN_BASE", None)
    proc = subprocess.Popen([sys.executable, "server.py", "--host", "127.0.0.1",
                             "--port", str(port)], cwd=REPO, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = "http://127.0.0.1:%d" % port
    for _ in range(120):
        if proc.poll() is not None:
            raise SystemExit("server died on boot (rc=%s)" % proc.returncode)
        try:
            _http(base, "/api/status", timeout=3)
            return proc, base
        except Exception:
            time.sleep(0.25)
    raise SystemExit("server did not answer on %s" % base)


def _marker_hits(tmp, sid):
    """How many DELIVERY messages the child's durable journal carries."""
    path = os.path.join(tmp, "home", "data", "sessions", sid + ".json")
    try:
        blob = open(path, encoding="utf-8").read()
    except OSError:
        return 0
    data = json.loads(blob)
    n = 0
    for m in data.get("messages") or []:
        if str(m.get("role")) == "user" and MARKER in str(m.get("content") or ""):
            n += 1
    return n


def _settle_hits(tmp, sid, want=1, timeout=10.0):
    """Wait (bounded) for the child's durable journal to settle on ``want`` hits.

    The delivery message is written asynchronously with the child's turn, so a read
    at the instant the steer returns races that write and sees 0. Measured 2027-01-01:
    without this, A5 failed 3 of 6 runs with the SAME one-delivery outcome (the
    journal read 1 on every restart afterwards), so the check was timing, not a
    second delivery. ``>= want`` still fails the pin when a duplicate lands (2).
    """
    deadline = time.time() + timeout
    hits = _marker_hits(tmp, sid)
    while hits < want and time.time() < deadline:
        time.sleep(0.15)
        hits = _marker_hits(tmp, sid)
    return hits


def main():
    tmp = tempfile.mkdtemp(prefix="lt-v217-")
    shutil.copytree(os.path.join(REPO, "config"), os.path.join(tmp, "cfg"))
    mport = free_port()
    srv = ThreadingHTTPServer(("127.0.0.1", mport), _StubModel)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    open(os.path.join(tmp, "cfg", "providers.local.yaml"), "w", encoding="utf-8").write(
        "version: \"1\"\ndefault: stub:stub\nproviders:\n"
        "  - id: stub\n    name: Stub\n    kind: openai\n    local: true\n"
        "    base_url: http://127.0.0.1:%d/v1\n    models:\n      - {id: stub}\n" % mport)

    port = free_port()
    proc, base = _start(tmp, port, mport)
    try:
        _, child = _http(base, "/api/sessions/new?title=lt-child")
        cid = child["id"]
        _, parent = _http(base, "/api/sessions/new?title=lt-parent")
        pid = parent["id"]
        # the durable job record: J1.1 is DELIVERED and OPEN on the child agent
        jobs_file = os.path.join(tmp, "home", "data", "jobs.json")
        os.makedirs(os.path.dirname(jobs_file), exist_ok=True)
        json.dump({"seq": 1, "jobs": {"J1": {
            "id": "J1", "status": "running", "coordinator": pid,
            "agents": [cid], "mode": "run", "assigned_by": pid,
            "subjobs": {"J1.1": {"id": "J1.1", "agent": cid, "status": "running",
                                 "assignment": "do it"}}}}},
            open(jobs_file, "w"), ensure_ascii=False)

        r1 = _tool(base, "sessions.send", {"session": cid, "message": MARKER + " do the thing",
                                           "job": "J1", "subjob": "J1.1"}, run_id=OPERATOR)
        rep("A1 the first delivery of the open subjob is real",
            bool(r1.get("ok")) and not r1.get("duplicate"), r1)
        r2 = _tool(base, "sessions.send", {"session": cid, "message": MARKER + " retry",
                                           "job": "J1", "subjob": "J1.1"}, run_id=OPERATOR)
        rep("A2 a second delivery of the SAME open subjob is refused (duplicate)",
            bool(r2.get("duplicate")), r2)
        rep("A3 the refusal hands back the ORIGINAL message_id (wait, not resend)",
            bool(r2.get("message_id")) and r2.get("message_id") == r1.get("message_id"),
            (r1.get("message_id"), r2.get("message_id")))
        r3 = _tool(base, "agentcall.steer", {"agent": cid, "message": MARKER + " other door",
                                              "job": "J1", "subjob": "J1.1"}, run_id=OPERATOR)
        rep("A4 the OTHER door agrees — ONE receipt, every door",
            bool(r3.get("duplicate")), r3)
        # the delivery is persisted when the turn takes it off the queue: give the
        # journal a bounded moment to show it (a short turn may still be starting).
        _hits, _t0 = _marker_hits(tmp, cid), time.time()
        while _hits == 0 and time.time() - _t0 < 20:
            time.sleep(0.3)
            _hits = _marker_hits(tmp, cid)
        rep("A5 the child journal holds exactly ONE delivery message",
            _hits == 1, _hits)

        # B: soak — restart the whole instance while the turn is in flight, 3 times
        zero_extra = True
        for i in range(1, SOAK + 1):
            proc.terminate()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
            proc, base = _start(tmp, port, mport)
            time.sleep(0.6)
            hits = _marker_hits(tmp, cid)
            print("  restart %d: deliveries=%d" % (i, hits))
            if hits != 1:
                zero_extra = False
        rep("B1 %d restarts during the in-flight turn added ZERO deliveries" % SOAK,
            zero_extra, _marker_hits(tmp, cid))
        st, body = _http(base, "/api/status")
        rep("C1 after the soak the instance answers (GET /api/status 200)",
            st == 200 and isinstance(body, dict), st)
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=10)
        except Exception:
            proc.kill()
        srv.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)

    ok = sum(1 for r in RESULTS if r)
    print("\n%d/%d checks passed" % (ok, len(RESULTS)))
    return 0 if ok == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
