#!/usr/bin/env python3
"""e1d567589559 — agentcall namespace OWNS the launch engine, shares the rest.

2026-12-12 (evo/agentcall-own, ownership reversal): `agentcall.launch` no
longer forwards to `graph.agentcall` — it IS the engine (delegation gate via
`architect.execute` for job.create/dispatch/wait, the idempotency map and the
coordinator clearing live here). `agentcall.read` and the `job` branch of
`agentcall.wait` are owned the same way (`delegate.status` / `job.wait`
through the same gated entry). `_steer`, `_stop` and the `message_id` branch
still forward to `sessions.*` (step 2 moves them onto the shared delivery and
abort paths; the `sessions.*` transport verbs stay as the low-level session
surface). Only `graph` may call another tool; this module calls NO tool for
launch/read/job-wait. All five verbs are `delegation`-gated (org position:
any coordinator over its subtree; architect/telegram pass automatically),
never architect-only.

Locked here (stubbed engine — deterministic, no server):
  * 5 schemas, all origin delegation; verb routing both spellings;
  * launch owns the engine: keys map + coordinator clearing + delivery line
    here, zero `_tools.execute("graph.agentcall")`, zero `_tools.execute("job.*`;
  * launch calls job.create/dispatch/wait through the ONE gated entry;
  * steer forwards to+message (+key), read returns the delegate engine result,
    wait routes message_id->sessions.wait / job->owned job.wait and refuses
    neither/both, stop forwards to;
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

# --- A: static ------------------------------------------------------------------
verbs = ["launch", "steer", "read", "wait", "stop"]
check("A1 five schemas, all gated by org position (delegation)",
      all('"agentcall.%s"' % v in A for v in verbs)
      and A.count('"_origin": "delegation"') == 5
      and '"_origin": "exclusive"' not in A)
check("A2 verb routing both spellings",
      all('"%s"' % v in A for v in verbs) and "agentcall." in A)
check("A3 owned engines route through the one gated entry",
      "architect.execute" in A
      and '"job.create"' in A and '"job.dispatch"' in A and '"job.wait"' in A
      and '"delegate.status"' in A)
check("A4 launch owns its engine: keys, clearing, delivery line, no tool wrap",
      "_AGENTCALL_KEYS" in A and "agentcall_keys" in A
      and "def _clear_coordinator(" in A and "inbox" in A and "report(" in A
      and '_tools.execute("graph.agentcall")' not in A
      and '_tools.execute("job.create")' not in A
      and '_tools.execute("job.dispatch")' not in A
      and '_tools.execute("job.wait")' not in A)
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

# --- C: EXECUTED with a stubbed gated entry --------------------------------------
import longrun.tools.promoted.agentcall as AC

gated = []
tools_calls = []


def _fake_arch_execute(name, args, run_id=None):
    gated.append((name, dict(args)))
    if name == "job.create":
        return {"ok": True, "job": {"id": "J7", "agents": ["A1"]}}
    if name == "job.dispatch":
        return {"ok": True, "job": "J7", "status": "running"}
    if name == "job.wait":
        return {"ok": True, "job": "J7", "status": "done", "state": "done"}
    if name == "delegate.status":
        return {"ok": True, "agent": "A1", "running": True}
    return {"ok": False, "error": "unexpected " + name}


def _fake_tools_execute(name, args, run_id=None):
    tools_calls.append((name, dict(args)))
    if name == "sessions.send":
        return {"ok": True, "mode": "steer", "message_id": "M1"}
    if name == "sessions.wait":
        return {"ok": True, "state": "done"}
    if name == "sessions.stop":
        return {"ok": True, "stopped": True}
    return {"ok": False, "error": "unexpected " + name}


import longrun.agent.architect as _ARCH
import longrun.tools.tools as _TOOLS
_ARCH.execute = _fake_arch_execute
_TOOLS.execute = _fake_tools_execute
AC._clear_coordinator = lambda jid: {"ok": True}
AC._AGENTCALL_KEYS.clear()

r = AC._launch({"agents": ["A1", "A2"], "aim": "do", "deps": {"A2": ["A1"]},
                "blocked_by": ["J1"]}, run_id="S1")
check("C1 launch owns the engine through the gated entry",
      r.get("ok") and r.get("job") == "J7" and r.get("workers") == ["A1", "A2"]
      and r.get("mode") == "dispatched", str(r.get("mode")))
names = [c[0] for c in gated]
check("C2 launch sequence: create then dispatch, no tool wrap",
      names == ["job.create", "job.dispatch"] and not tools_calls,
      str(names))
create_args = gated[0][1]
check("C3 create carries workers+aim+deps+blocked_by through the gate",
      create_args.get("agents") == ["A1", "A2"]
      and create_args.get("aim") == "do"
      and create_args.get("deps") == {"A2": ["A1"]}
      and create_args.get("blocked_by") == ["J1"], str(create_args))
out = r.get("stdout") or ""
check("C4 stdout: shared delivery line + first-read hint + both job links",
      "AgentCall to 2 workers" in out and "delegate.status {A1}" in out
      and 'call job.get {"job":"J7"}' in out
      and "Open the job thread: J7." in out, out[:120])

gated[:] = []
r = AC._launch({"agent": "A1", "aim": "solo", "stage_only": True}, run_id="S1")
check("C5 stage_only creates without running",
      r.get("ok") and r.get("mode") == "staged"
      and [c[0] for c in gated] == ["job.create"], str(r.get("mode")))

gated[:] = []
r = AC._launch({"agent": "A1", "aim": "now", "wait": True, "timeout_secs": 30},
               run_id="S1")
check("C6 wait:true blocks bounded through the owned job.wait",
      r.get("ok") and r.get("mode") == "waited"
      and ("job.wait",) == tuple(c[0] for c in gated if c[0] == "job.wait")
      and gated[-1][1].get("timeout_secs") == 30, str(r.get("mode")))

gated[:] = []
tools_calls[:] = []
AC._AGENTCALL_KEYS.clear()
import longrun.orchestrate.jobs as _JM
_real_jobs = _JM.JOBS


class _FakeJobs:
    def get(self, jid):
        return {"id": "J7"} if jid == "J7" else {}


_JM.JOBS = _FakeJobs()
try:
    r4 = AC._launch({"agent": "A1", "aim": "once", "idempotency_key": "K1"})
    n1 = len(gated)
    r5 = AC._launch({"agent": "A1", "aim": "once", "idempotency_key": "K1"})
finally:
    _JM.JOBS = _real_jobs
check("C7 same key reuses the launched job, no duplicate",
      r4.get("job") == "J7" and r5.get("reused") is True
      and r5.get("job") == "J7" and len(gated) == n1, "gated=%d->%d" % (n1, len(gated)))

check("C8 refuses: no agents", AC._launch({"aim": "x"}).get("ok") is False)
check("C9 refuses: no aim", AC._launch({"agents": ["A1"]}).get("ok") is False)
check("C10 refuses: wait+stage_only",
      AC._launch({"agents": ["A1"], "aim": "x", "wait": True,
                  "stage_only": True}).get("ok") is False)
check("C11 refuses: non-dict deps",
      AC._launch({"agents": ["A1"], "aim": "x",
                  "deps": ["A1"]}).get("ok") is False)

tools_calls[:] = []
r = AC._steer({"agent": "A1", "message": "hi", "idempotency_key": "K2"}, run_id="S1")
check("C12 steer forwards to+message (+key), uniform agent addressing",
      r.get("mode") == "steer" and r.get("via") == "agentcall.steer"
      and tools_calls[-1] == ("sessions.send", {"to": "A1", "message": "hi",
                                               "idempotency_key": "K2",
                                               "_session": "S1"}), str(tools_calls[-1]))

r = AC._read({"agent": "A1"}, run_id="S1")
check("C13 read is owned through the gated delegate engine",
      r.get("agent") == "A1" and r.get("via") == "agentcall.read"
      and gated[-1][0] == "delegate.status"
      and gated[-1][1].get("agent") == "A1", str(gated[-1]))

tools_calls[:] = []
r = AC._wait({"message_id": "M1"}, run_id="S1")
check("C14 wait routes message_id to sessions.wait (step-2 hole)",
      tools_calls[-1][0] == "sessions.wait"
      and tools_calls[-1][1].get("message_id") == "M1", str(tools_calls[-1]))
gated[:] = []
r = AC._wait({"job": "J7", "timeout_secs": 30}, run_id="S1")
check("C15 wait routes job to the owned job.wait",
      gated[-1][0] == "job.wait" and gated[-1][1].get("timeout_secs") == 30,
      str(gated[-1]))
check("C16 wait refuses neither/both",
      AC._wait({}, run_id="S1").get("ok") is False
      and AC._wait({"job": "J", "message_id": "M"}).get("ok") is False)

tools_calls[:] = []
r = AC._stop({"agent": "A1"}, run_id="S1")
check("C17 stop forwards to (step-2 hole)",
      r.get("via") == "agentcall.stop" and tools_calls[-1][0] == "sessions.stop"
      and tools_calls[-1][1].get("to") == "A1", str(tools_calls[-1]))

check("C18 refuses: steer w/o message, read/stop w/o agent",
      AC._steer({"agent": "A1"}).get("ok") is False
      and AC._read({}).get("ok") is False
      and AC._stop({}).get("ok") is False)

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
