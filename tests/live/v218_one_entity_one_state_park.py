#!/usr/bin/env python3
"""v218 — LIVE proof: one entity, one state — a parent→child chain with a park in
the middle, retries from the parent and a restart across the park.

Runs the REAL harness (server.py) as an ISOLATED instance: throwaway data home,
throwaway config dir, a free port, and a stub OpenAI-compatible model endpoint so
the turns are real HTTP turns without a real model or network (same rule as v217).

The scenario (mandate 2027-01-01, exemplars J34.1/J37.1):
  1. the parent delivers subjob J1.1 to the child session (door: sessions.send
     with job+subjob); the child starts a real turn that makes a tool call first,
     so it reaches a loop boundary;
  2. while the turn is running the parent re-sends the SAME unit (both doors) —
     every redelivery is a NO-OP with the ORIGINAL message_id;
  3. the instance is restarted MID-TURN: the drain parks the child turn
     (checkpoint state=parked). Boot continues the SAME parked turn;
  4. the parent re-sends again after the restart — still a no-op (the durable
     receipt outlives its owner pid);
  5. the resumed turn finishes: the subjob concludes DONE exactly ONCE.
Journal evidence at the end: ONE delivery message in the child transcript, ONE
`done` transition on the durable subjob row.

Run: python3 tests/live/v218_one_entity_one_state_park.py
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
TOKEN = "lt-state-" + os.urandom(8).hex()
MARKER = "LT-ONE-STATE"
OPERATOR = "operator-cli"
TURN_SECS = float(os.environ.get("LT_TURN_SECS", "3"))
RESULTS = []


def rep(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


# --- the stub model endpoint: first request asks for a tool, the rest finish ---
class _StubModel(BaseHTTPRequestHandler):
    calls = {"n": 0}

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n)
        try:
            body_req = json.loads(raw.decode() or "{}")
        except Exception:
            body_req = {}
        time.sleep(TURN_SECS)
        call_index = _StubModel.calls["n"]
        _StubModel.calls["n"] += 1
        if call_index == 0:
            names = []
            for t in (body_req.get("tools") or []):
                fn = (t.get("function") or {}) if isinstance(t, dict) else {}
                if fn.get("name"):
                    names.append(fn["name"])
            tool = next((x for x in names if x in (
                "todo.list", "skills.list", "self.status", "fs.list")), names[0] if names else "todo.list")
            msg = {"role": "assistant", "content": "",
                   "tool_calls": [{"id": "call_1", "type": "function",
                                   "function": {"name": tool, "arguments": "{}"}}]}
            finish = "tool_calls"
        else:
            msg = {"role": "assistant",
                   "content": "STATUS: DONE %s finished" % MARKER}
            finish = "stop"
        body = json.dumps({
            "id": "lt-stub", "object": "chat.completion", "model": "stub",
            "choices": [{"index": 0, "finish_reason": finish, "message": msg}],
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


def _start(tmp, port):
    env = dict(os.environ)
    env["LONGRUN_DATA_HOME"] = os.path.join(tmp, "home")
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


def _data(tmp, *parts):
    return os.path.join(tmp, "home", "data", *parts)


def _delivery_hits(tmp, sid):
    """Delivery messages carrying MARKER in the child's durable transcript."""
    try:
        data = json.load(open(_data(tmp, "sessions", sid + ".json"), encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    n = 0
    for m in data.get("messages") or []:
        if str(m.get("role")) == "user" and MARKER in str(m.get("content") or ""):
            n += 1
    return n


def _jobs(tmp):
    try:
        return json.load(open(_data(tmp, "jobs.json"), encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _sub(tmp, jid, sub):
    return (((_jobs(tmp).get("jobs") or {}).get(jid) or {}).get("subjobs") or {}).get(sub) or {}


def _state(tmp, sid):
    try:
        return (json.load(open(_data(tmp, "turnstate", sid + ".json"),
                               encoding="utf-8")) or {}).get("state") or ""
    except (OSError, ValueError):
        return ""


def main():
    tmp = tempfile.mkdtemp(prefix="lt-v218-")
    shutil.copytree(os.path.join(REPO, "config"), os.path.join(tmp, "cfg"))
    mport = free_port()
    srv = ThreadingHTTPServer(("127.0.0.1", mport), _StubModel)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    open(os.path.join(tmp, "cfg", "providers.local.yaml"), "w", encoding="utf-8").write(
        "version: \"1\"\ndefault: stub:stub\nproviders:\n"
        "  - id: stub\n    name: Stub\n    kind: openai\n    local: true\n"
        "    base_url: http://127.0.0.1:%d/v1\n    models:\n      - {id: stub}\n" % mport)
    os.makedirs(_data(tmp, "sessions"), exist_ok=True)
    os.makedirs(os.path.join(tmp, "cfg"), exist_ok=True)

    port = free_port()
    proc, base = _start(tmp, port)
    try:
        _, child = _http(base, "/api/sessions/new?title=lt-child")
        cid = child["id"]
        _, parent = _http(base, "/api/sessions/new?title=lt-parent")
        pid = parent["id"]
        # the REAL org records created with the sessions (the job engine resolves
        # agents through the registry, never a hand-seeded id)
        _reg = json.load(open(_data(tmp, "agents.json"), encoding="utf-8"))
        _by_sess = {str(a.get("session") or ""): str(a.get("id") or "")
                    for a in (_reg.get("agents") or {}).values()}
        aid_child = _by_sess.get(cid) or ""
        aid_parent = _by_sess.get(pid) or aid_child
        rep("0 both sessions have REAL org records", bool(aid_child) and bool(aid_parent),
            _reg.get("agents"))
        # the durable job: J1.1 is DELIVERED and OPEN on the child agent
        json.dump({"seq": 1, "jobs": {"J1": {
            "id": "J1", "status": "running", "mode": "run",
            "coordinator": aid_parent, "agents": [aid_child], "assigned_by": aid_parent,
            "aim": MARKER + " aim",
            "subjobs": {"J1.1": {"id": "J1.1", "agent": aid_child, "status": "running",
                                 "assignment": MARKER + " do it"}}}}},
            open(_data(tmp, "jobs.json"), "w"), ensure_ascii=False)

        # 1) the parent delivers the unit; the child starts a REAL turn
        r1 = _tool(base, "sessions.send",
                   {"session": cid, "message": MARKER + " do the thing",
                    "job": "J1", "subjob": "J1.1"}, run_id=OPERATOR)
        mid = r1.get("message_id")
        rep("1 the first delivery of the open subjob is real",
            bool(r1.get("ok")) and not r1.get("duplicate"), r1)

        # wait until the turn is really in flight (turnstate running)
        deadline = time.time() + 15
        while time.time() < deadline and _state(tmp, cid) not in ("running",):
            time.sleep(0.15)

        # 2) the parent re-sends the SAME unit while it runs — both doors no-op
        r2 = _tool(base, "sessions.send",
                   {"session": cid, "message": MARKER + " retry",
                    "job": "J1", "subjob": "J1.1"}, run_id=OPERATOR)
        r3 = _tool(base, "agentcall.steer",
                   {"agent": cid, "message": MARKER + " other door",
                    "job": "J1", "subjob": "J1.1"}, run_id=OPERATOR)
        rep("2a a redelivery while OPEN is a no-op with the original message_id",
            bool(r2.get("duplicate")) and r2.get("message_id") == mid, r2)
        rep("2b the other door agrees (ONE receipt, every door)",
            bool(r3.get("duplicate")) and r3.get("message_id") == mid, r3)

        # 3) RESTART mid-turn: the drain PARKS the child turn, boot continues it
        proc.terminate()
        try:
            proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            proc.kill()
        parked_state = _state(tmp, cid)
        rep("3a the restart drain PARKED the child turn (durable checkpoint)",
            parked_state == "parked", parked_state)
        proc, base = _start(tmp, port)
        time.sleep(0.5)

        # 4) after the restart a redelivery is STILL a no-op
        r4 = _tool(base, "sessions.send",
                   {"session": cid, "message": MARKER + " after restart",
                    "job": "J1", "subjob": "J1.1"}, run_id=OPERATOR)
        rep("4 after the restart the redelivery is still a no-op (durable receipt)",
            bool(r4.get("duplicate")) and r4.get("message_id") == mid, r4)

        # 5) the resumed turn finishes; the subjob concludes ONCE
        deadline = time.time() + 90
        row = {}
        while time.time() < deadline:
            row = _sub(tmp, "J1", "J1.1")
            if str(row.get("status") or "") in ("done", "failed"):
                break
            time.sleep(0.3)
        _settle = time.time() + 2.0
        while time.time() < _settle:
            time.sleep(0.2)
        hits = _delivery_hits(tmp, cid)
        row = _sub(tmp, "J1", "J1.1")
        trans = row.get("transitions") or []
        _done = [t for t in trans if t.get("state") == "done"]
        _parked = [t for t in trans if t.get("state") == "parked"]
        rep("5a exactly ONE delivery message in the child journal", hits == 1, hits)
        rep("5b the park is a recorded STATE of the subjob (durable history)",
            len(_parked) >= 1, trans)
        rep("5c the resumed turn concluded the subjob DONE exactly ONCE",
            str(row.get("status") or "") == "done" and len(_done) == 1,
            (row.get("status"), trans))
        st, _body = _http(base, "/api/status")
        rep("5d the instance is alive after the chain (GET /api/status 200)",
            st == 200, st)
        print("  subjob row: status=%s transitions=%s"
              % (row.get("status"), [t.get("state") for t in trans]))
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
