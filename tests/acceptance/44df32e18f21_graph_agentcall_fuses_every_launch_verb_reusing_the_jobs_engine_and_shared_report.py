#!/usr/bin/env python3
"""44df32e18f21 — graph.agentcall fuses every launch verb, reusing old engines.

2026-12-12: parallel dispatches make N independent jobs with no order; the model
has 4 launch spellings for one engine. AgentCall is the ONE fused call (1..N
workers, deps, blocked_by, detached/wait, idempotency key, stage_only) built
ONLY from existing pieces: job.create/job.dispatch/job.wait via _tools.execute,
_clear_coordinator, inbox.report. No existing tool was modified.

Locked here (executed with a stubbed engine — deterministic, no server):
  * refuses without agents / without aim / wait+stage_only / non-dict deps;
  * create carries agents+deps+blocked_by+coordinator:""; dispatch runs unless
    stage_only; wait calls job.wait bounded; key reuse short-circuits create;
  * stdout carries the shared report line, the delegate.status first-read hint,
    the copyable `call job.get` command and the plain-prose thread line;
  * static: schema + verb routing + the three card branches exist.
Run: python3 tests/acceptance/44df32e18f21_....py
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


G = src("src/longrun/tools/promoted/graph.py")
C = src("webui/assets/app/04-toolcards.js")

# --- A: static wiring ---------------------------------------------------------
check("A1 handler exists and reuses engines, adds no second one",
      "def _agentcall(" in G and '_tools.execute("job.create"' in G
      and '_tools.execute("job.dispatch"' in G and '_tools.execute("job.wait"' in G
      and "_clear_coordinator(jid)" in G and "inbox" in G and "report(" in G)
check("A2 verb routed both spellings", '"agentcall"' in G and "agentcall" in G)
check("A3 schema names every fused feature",
      all(k in G for k in ("idempotency_key", "blocked_by", "stage_only", '"wait"'))
      and "delegate.status" in G)
check("A4 card label branch (one-line anatomy, job at END)",
      't === "graph.agentcall"' in C and "AgentCall" in C)
check("A5 args-text + sheet branches reuse shared helpers",
      "_jobSheetInto(card, _aj)" in C and "_linkJobs" in C)

# --- B: EXECUTED with a stubbed engine -----------------------------------------
sys.path.insert(0, os.path.join(REPO, "src"))
import longrun.tools.promoted.graph as GM

calls = []


def _fake_execute(name, args, run_id=None):
    calls.append((name, dict(args)))
    if name == "job.create":
        return {"ok": True, "job": {"id": "J7"}}
    if name == "job.dispatch":
        return {"ok": True}
    if name == "job.wait":
        return {"ok": True, "job": "J7", "status": "done"}
    return {"ok": False, "error": "unexpected " + name}


GM._tools.execute = _fake_execute
GM._clear_coordinator = lambda jid: {"ok": True}
GM._AGENTCALL_KEYS.clear()

r = GM._agentcall({"agents": ["A1", "A2"], "aim": "do the thing",
                   "deps": {"A2": ["A1"]}, "blocked_by": ["J1"]}, run_id="S1")
check("B1 fused launch ok over the stubbed engine",
      r.get("ok") and r.get("job") == "J7" and r.get("workers") == ["A1", "A2"]
      and r.get("mode") == "dispatched", str(r.get("mode")))
names = [c[0] for c in calls]
check("B2 create+dispatch called, nothing else invented",
      names == ["job.create", "job.dispatch"], str(names))
create_args = calls[0][1]
check("B3 create carries workers+deps+blocked_by+cleared coordinator",
      create_args.get("agents") == ["A1", "A2"]
      and create_args.get("deps") == {"A2": ["A1"]}
      and create_args.get("blocked_by") == ["J1"]
      and create_args.get("coordinator") == "", str(create_args))
out = r.get("stdout") or ""
check("B4 stdout: shared report + first-read hint + both job links",
      "job.wait" in out and "delegate.status {A1}" in out
      and 'call job.get {"job":"J7"}' in out
      and "Open the job thread: J7." in out, out[:120])

calls.clear()
r2 = GM._agentcall({"agent": "A1", "aim": "solo", "stage_only": True}, run_id="S1")
check("B5 stage_only creates without running",
      r2.get("ok") and r2.get("mode") == "staged"
      and [c[0] for c in calls] == ["job.create"], str(r2.get("mode")))

calls.clear()
r3 = GM._agentcall({"agent": "A1", "aim": "now", "wait": True, "timeout_secs": 30},
                   run_id="S1")
check("B6 wait:true blocks bounded via job.wait, never a poll loop",
      r3.get("ok") and r3.get("mode") == "waited"
      and ("job.wait",) == tuple(c[0] for c in calls if c[0] == "job.wait")
      and calls[-1][1].get("timeout_secs") == 30, str(r3.get("mode")))

calls.clear()
GM._AGENTCALL_KEYS.clear()
GM._tools.execute = _fake_execute
import longrun.orchestrate.jobs as _JM
_real_jobs = _JM.JOBS


class _FakeJobs:
    def get(self, jid):
        return {"id": "J7"} if jid == "J7" else {}


_JM.JOBS = _FakeJobs()
try:
    r4 = GM._agentcall({"agent": "A1", "aim": "once", "idempotency_key": "K1"})
    n1 = len(calls)
    r5 = GM._agentcall({"agent": "A1", "aim": "once", "idempotency_key": "K1"})
finally:
    _JM.JOBS = _real_jobs
check("B7 same key reuses the launched job, no duplicate",
      r4.get("job") == "J7" and r5.get("reused") is True
      and r5.get("job") == "J7" and len(calls) == n1, "calls=%d->%d" % (n1, len(calls)))

check("B8 refuses: no agents", GM._agentcall({"aim": "x"}).get("ok") is False)
check("B9 refuses: no aim", GM._agentcall({"agents": ["A1"]}).get("ok") is False)
check("B10 refuses: wait+stage_only",
      GM._agentcall({"agents": ["A1"], "aim": "x", "wait": True,
                     "stage_only": True}).get("ok") is False)
check("B11 refuses: non-dict deps",
      GM._agentcall({"agents": ["A1"], "aim": "x",
                     "deps": ["A1"]}).get("ok") is False)

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
