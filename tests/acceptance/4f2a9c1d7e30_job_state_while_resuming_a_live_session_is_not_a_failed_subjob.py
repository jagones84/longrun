#!/usr/bin/env python3
"""4f2a9c1d7e30 — a subjob whose SESSION IS STILL LIVE must not read `failed`.

Register 20261230-1851 (jobs J67/A43, J66/A10): an attempt that ends with open
steps is recorded `failed` by `_one_impl`, while the session can still be
MID-TURN — the job record is closed on the worker thread's SSE drain and the
session's own turn (or a resumed one) keeps running. `job.get` / `job.wait`
rendered that historical ATTEMPT verdict as the CURRENT state, so an orchestrator
concluded the delegate had failed and re-dispatched the same work.

The read model now asks the live truth (`events.turn_active`): a `failed` run or
subjob whose session has a turn in flight reads `resuming` (the job too), with the
attempt verdict kept under `attempt_state`/`attempt_status`. The overlay is a READ
view — the store, and the writer path (`_one_impl`, `_run`), still see the raw
record — and it fires ONLY on a live session: a dead subjob still reads `failed`.

Deterministic: temp stores, `_run_agent` / `open_steps` stubbed, no model, no
server, no network.
Run: python3 tests/acceptance/4f2a9c1d7e30_job_state_while_resuming_a_live_session_is_not_a_failed_subjob.py
"""

import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-4f2a-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(TMP, "jobs.json")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_GRAPH_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import agents as AG      # noqa: E402
from longrun.agent import architect as ARCH  # noqa: E402
from longrun.core import events as EV       # noqa: E402
from longrun.orchestrate import jobs as JM  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


rec = AG.REGISTRY.designate("s-4f2a9c1d7e30", name="Worker4F2A")["agent"]
AID, SID = rec["id"], rec["session"]


def wait_done(jid, timeout=20.0):
    end = time.time() + timeout
    while time.time() < end:
        j = JM.JOBS.get(jid) or {}
        if j.get("status") not in ("created", "running", "blocked"):
            return j
        time.sleep(0.1)
    return JM.JOBS.get(jid) or {}


# ---- A. the attempt ends `failed` leaving OPEN steps (the escalation case) ----
def _no_status(*_a, **_k):
    return "I am still working — no verdict in this reply."


def _open(_sid):
    return ["step one", "step two"]


_real_run, _real_open = JM.JOBS._run_agent, JM.open_steps
JM.JOBS._run_agent = _no_status
JM.open_steps = _open
try:
    r = JM.JOBS.create(aim="4f2a9c1d7e30 resuming job", coordinator=AID,
                       agents=[AID], mode="run")
    JID = (r.get("job") or {}).get("id")
    JM.JOBS.dispatch(JID)
    raw = wait_done(JID)
finally:
    JM.JOBS._run_agent = _real_run
    JM.open_steps = _real_open

check("A1 the attempt's own record is `failed` (partial job)",
      raw.get("status") == "partial"
      and ((raw.get("runs") or {}).get(AID) or {}).get("state") == "failed",
      (raw.get("status"), (raw.get("runs") or {}).get(AID)))

# ---- B. WHILE the session is live (resume turn in flight) it must NOT read failed
EV.register_active(SID, {"ev0": 0, "ts": time.time()}, turn_id="4f2a-resume")
try:
    live = JM.JOBS.read(JID) or {}
    lrun = (live.get("runs") or {}).get(AID) or {}
    lsub = (live.get("subjobs") or {}).get(JID + ".1") or {}
    check("B1 job.get reads `resuming` (not partial/failed) while the session is live",
          live.get("status") == "resuming", live.get("status"))
    check("B2 the run reads `resuming` and keeps the attempt verdict + the live session",
          lrun.get("state") == "resuming" and lrun.get("attempt_state") == "failed"
          and lrun.get("live_session") == SID, lrun)
    check("B3 the subjob row reads `resuming` too (attempt_status kept)",
          lsub.get("status") == "resuming" and lsub.get("attempt_status") == "failed",
          lsub)
    check("B4 the error text of the attempt is NOT dropped",
          "step one" in str(lrun.get("error") or ""), lrun.get("error"))
    check("B5 the record also names the live session beside the state",
          (live.get("resuming") or {}).get("sessions", {}).get(AID) == SID,
          live.get("resuming"))
    # the STORE (writer path) is untouched: `get`, not `read`
    raw2 = JM.JOBS.get(JID) or {}
    check("B6 the overlay is a READ view — the raw record still says partial/failed",
          raw2.get("status") == "partial"
          and ((raw2.get("runs") or {}).get(AID) or {}).get("state") == "failed",
          raw2.get("status"))
    # job.detail (the job.get TOOL) goes through the same overlay
    det = JM.JOBS.detail(JID) or {}
    check("B7 job.get (detail) reads `resuming`", det.get("status") == "resuming",
          det.get("status"))
    # job.wait must NOT end on the stale verdict — it blocks and reports `waiting`
    w = ARCH.execute("job.wait", {"job": JID, "timeout_secs": 5})
    check("B8 job.wait does not end on the failed attempt (still waiting, resuming)",
          w.get("state") == "waiting" and w.get("status") == "resuming",
          (w.get("state"), w.get("status")))
finally:
    EV.forget_session_runtime(SID)

# ---- C. the session is GONE: the same job must read failed again (no blanket)
dead = JM.JOBS.read(JID) or {}
check("C1 with the session idle a genuinely failed subjob still reads failed",
      dead.get("status") == "partial"
      and ((dead.get("runs") or {}).get(AID) or {}).get("state") == "failed",
      (dead.get("status"), (dead.get("runs") or {}).get(AID)))
check("C2 and it carries no `resuming` block", not dead.get("resuming"), dead.get("resuming"))
wd = ARCH.execute("job.wait", {"job": JID, "timeout_secs": 5})
check("C3 job.wait ends AT ONCE with the failed verdict (never suppressed)",
      wd.get("state") == "done" and wd.get("status") == "partial"
      and str(wd.get("stdout") or "").startswith("job %s ended: partial" % JID)
      and (((JM.JOBS.read(JID) or {}).get("runs") or {}).get(AID) or {}).get("state")
      == "failed", (wd.get("state"), wd.get("status"), str(wd.get("stdout"))[:120]))

# ---- D. a DONE job is untouched by the overlay -------------------------------
def _done(*_a, **_k):
    return "All the work is here.\n\nSTATUS: DONE"


JM.JOBS._run_agent = _done
try:
    r2 = JM.JOBS.create(aim="4f2a9c1d7e30 done job", coordinator=AID,
                        agents=[AID], mode="run")
    J2 = (r2.get("job") or {}).get("id")
    JM.JOBS.dispatch(J2)
    wait_done(J2)
finally:
    JM.JOBS._run_agent = _real_run

EV.register_active(SID, {"ev0": 0, "ts": time.time()}, turn_id="4f2a-done")
try:
    d2 = JM.JOBS.read(J2) or {}
    check("D1 a `done` job is unchanged even while its session is busy",
          d2.get("status") == "done"
          and ((d2.get("runs") or {}).get(AID) or {}).get("state") == "done",
          (d2.get("status"), (d2.get("runs") or {}).get(AID)))
finally:
    EV.forget_session_runtime(SID)

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
