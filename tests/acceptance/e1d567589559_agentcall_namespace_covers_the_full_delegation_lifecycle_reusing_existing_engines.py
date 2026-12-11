#!/usr/bin/env python3
"""e1d567589559 — agentcall namespace covers the full lifecycle, reusing engines.

2026-12-12: the table demanded a namespace that has everything (rows are
namespaces). `agentcall.*` (launch/steer/read/wait/stop) is a FACADE: uniform
`agent` addressing, every verb forwarding to the existing engine through
_tools.execute (graph.agentcall / sessions.send / delegate.status /
sessions.wait+job.wait / sessions.stop). No second scheduler, inbox or gate.

Locked here (stubbed engine — deterministic, no server):
  * 5 schemas, all origin exclusive; verb routing both spellings;
  * launch forwards the full fused arg set; steer forwards to+message (+key);
    read forwards agent; wait routes message_id->sessions.wait, job->job.wait
    and refuses neither/both; stop forwards to;
  * every forward target provably exists (sessions ns, delegate/job maps,
    graph.agentcall routing, promoted discovery);
  * card: 5 label branches + args branches + the shared sheet renderer.
Run: python3 tests/acceptance/e1d567589559_....py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


def src(rel):
    with open(os.path.join(REPO, rel)) as f:
        return f.read()


A = src("src/longrun/tools/promoted/agentcall.py")
C = src("webui/assets/app/04-toolcards.js")
G = src("src/longrun/tools/promoted/graph.py")

# --- A: static ------------------------------------------------------------------
verbs = ["launch", "steer", "read", "wait", "stop"]
check("A1 five schemas, all gated exclusive",
      all('"agentcall.%s"' % v in A for v in verbs)
      and A.count('"_origin": "exclusive"') == 5)
check("A2 verb routing both spellings",
      all('"%s"' % v in A for v in verbs) and "agentcall." in A)
check("A3 every forward target exists in the engines",
      '"delegate.status"' in src("src/longrun/agent/architect.py")
      and '"job.wait"' in src("src/longrun/agent/architect.py")
      and '"sessions"' in src("src/longrun/tools/tools.py")
      and "_agentcall" in G)
check("A4 no second engine: only forwards, no create/deliver/gate of its own",
      "JOBS.create" not in A and "inbox.deliver" not in A and "coordinator_scope" not in A
      and "_tools.execute" in A)
check("A5 card: 5 labels + args branches + shared sheet",
      all('t === "agentcall.%s"' % v in C for v in verbs)
      and "_jobSheetInto(card, _aj)" in C)

# --- B: discovery ---------------------------------------------------------------
sys.path.insert(0, os.path.join(REPO, "src"))
try:
    from longrun.core import matrix as _mtx
    pmap = _mtx.discover_promoted_tools()
    found = sorted(str(k) for k in pmap if str(k).startswith("agentcall."))
    check("B1 promoted discovery exposes all five verbs",
          found == ["agentcall.launch", "agentcall.read", "agentcall.steer",
                    "agentcall.stop", "agentcall.wait"], str(found))
except Exception as e:  # noqa: BLE001
    check("B1 promoted discovery exposes all five verbs", False, repr(e)[:120])

# --- C: EXECUTED with a stubbed engine -------------------------------------------
import longrun.tools.promoted.agentcall as AC

calls = []


def _fake_execute(name, args, run_id=None):
    calls.append((name, dict(args)))
    if name == "graph.agentcall":
        return {"ok": True, "job": "J7", "workers": ["A1"], "mode": "dispatched",
                "stdout": "AgentCall to 1 worker (A1) as job J7"}
    if name == "sessions.send":
        return {"ok": True, "mode": "steer", "message_id": "M1"}
    if name == "delegate.status":
        return {"ok": True, "agent": "A1", "running": True}
    if name in ("sessions.wait", "job.wait"):
        return {"ok": True, "state": "done"}
    if name == "sessions.stop":
        return {"ok": True, "stopped": True}
    return {"ok": False, "error": "unexpected " + name}


AC._tools.execute = _fake_execute

r = AC._launch({"agents": ["A1", "A2"], "aim": "do", "deps": {"A2": ["A1"]},
                      "blocked_by": ["J1"], "wait": True, "idempotency_key": "K"},
               run_id="S1")
check("C1 launch forwards the full fused set",
      r.get("job") == "J7" and calls[-1][0] == "graph.agentcall"
      and calls[-1][1].get("agents") == ["A1", "A2"]
      and calls[-1][1].get("deps") == {"A2": ["A1"]}
      and calls[-1][1].get("blocked_by") == ["J1"]
      and calls[-1][1].get("wait") is True, str(calls[-1][1]))

calls.clear()
r = AC._steer({"agent": "A1", "message": "hi", "idempotency_key": "K2"}, run_id="S1")
check("C2 steer forwards to+message (+key), uniform agent addressing",
      r.get("mode") == "steer" and r.get("via") == "agentcall.steer"
      and calls[-1] == ("sessions.send", {"to": "A1", "message": "hi",
                                          "idempotency_key": "K2",
                                          "_session": "S1"}), str(calls[-1]))

calls.clear()
r = AC._read({"agent": "A1"}, run_id="S1")
check("C3 read forwards agent",
      r.get("agent") == "A1" and r.get("via") == "agentcall.read"
      and calls[-1][0] == "delegate.status"
      and calls[-1][1].get("agent") == "A1", str(calls[-1]))

calls.clear()
r = AC._wait({"message_id": "M1"}, run_id="S1")
check("C4 wait routes message_id to sessions.wait",
      calls[-1][0] == "sessions.wait"
      and calls[-1][1].get("message_id") == "M1", str(calls[-1]))
calls.clear()
r = AC._wait({"job": "J7", "timeout_secs": 30}, run_id="S1")
check("C5 wait routes job to job.wait bounded",
      calls[-1][0] == "job.wait" and calls[-1][1].get("timeout_secs") == 30,
      str(calls[-1]))
check("C6 wait refuses neither/both",
      AC._wait({}, run_id="S1").get("ok") is False
      and AC._wait({"job": "J", "message_id": "M"}).get("ok") is False)

calls.clear()
r = AC._stop({"agent": "A1"}, run_id="S1")
check("C7 stop forwards to",
      r.get("via") == "agentcall.stop" and calls[-1][0] == "sessions.stop"
      and calls[-1][1].get("to") == "A1", str(calls[-1]))

check("C8 refuses: steer w/o message, read/stop w/o agent",
      AC._steer({"agent": "A1"}).get("ok") is False
      and AC._read({}).get("ok") is False
      and AC._stop({}).get("ok") is False)

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
