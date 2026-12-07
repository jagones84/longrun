#!/usr/bin/env python3
"""5bcbd96fab5c — a store write that fails while STARTING a worker must not lose the worker.

BUG-13 (`orchestrate/jobs.py`): `_one`, a worker's THREAD body, began with two
UNGUARDED store writes (`runs[aid] = running`, then the subjob row). The thread
target runs detached, so `Thread.join()` never re-raises: if either write raised
— a disk-full / permission error on the shared jobs store — the thread died with
the exception, NO run row was ever written, and `_run`'s `failed` list (which is
built from `runs`/`subjobs`) saw nothing. The job then closed as if the worker had
RUN: silent lost work, the exact class the operator hates.

Fix: the thread body is wrapped. A failure while starting the worker records the
worker as `failed` (best effort — the store itself may be what failed), so the
job closes `partial`, never `done`, and the loss is visible in `runs`/`subjobs`.

Deterministic: temp stores, `_run_agent` stubbed, and the store write is made to
fail exactly ONCE via a probe counter. No model, no server, no network.
Run: python3 tests/acceptance/5bcbd96fab5c_worker_store_failure_recorded.py
"""

import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1434-")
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
from longrun.orchestrate import jobs as JM  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


AID = AG.REGISTRY.designate("s-5bcbd96fab5c", name="Worker1434")["agent"]["id"]


def wait_done(jid, timeout=20.0):
    end = time.time() + timeout
    while time.time() < end:
        j = JM.JOBS.get(jid) or {}
        if j.get("status") not in ("created", "running", "blocked"):
            return j
        time.sleep(0.1)
    return JM.JOBS.get(jid) or {}


def make_job(goal):
    r = JM.JOBS.create(aim=goal, coordinator=AID, agents=[AID], mode="run")
    return (r.get("job") or {}).get("id")


def _ok(*_a, **_k):
    return "All the work is here.\n\nSTATUS: DONE"


_real_agent = JM.JOBS._run_agent
_real_update = JM.JOBS._update

# ---- A. the store write FAILS once, while starting the worker ----------------
_fail_once = {"armed": True}


def _flaky_update(jid, fn):
    """Raise ONCE, exactly on the write that sets the worker's run row `running`.

    Every store write is applied to a throwaway probe first; only the worker's
    "start" write (the FIRST statement of `_one`) matches, so the failure lands
    inside the worker thread — not on `_run`'s own bookkeeping.
    """
    if _fail_once["armed"]:
        probe = {"runs": {}}
        try:
            fn(probe)
        except Exception:  # noqa: BLE001 — a probe must never change behaviour
            pass
        if ((probe.get("runs") or {}).get(AID) or {}).get("state") == "running":
            _fail_once["armed"] = False
            raise OSError("simulated store failure")
    return _real_update(jid, fn)


JM.JOBS._run_agent = _ok
JM.JOBS._update = _flaky_update
try:
    JFAIL = make_job("5bcbd96fab5c store-failure job")
    JM.JOBS.dispatch(JFAIL)
    job = wait_done(JFAIL)
finally:
    JM.JOBS._update = _real_update
    JM.JOBS._run_agent = _real_agent

_run = (job.get("runs") or {}).get(AID) or {}
check("A0 the simulated store failure actually fired", _fail_once["armed"] is False)
check("A1 a worker killed by a store write does NOT let the job close `done`",
      job.get("status") != "done", job.get("status"))
check("A2 the worker is RECORDED (a `runs` row exists)", bool(_run), job.get("runs"))
check("A3 the worker's run row says `failed`", _run.get("state") == "failed", _run)
check("A4 the recorded error names the lost worker", "never finished" in str(_run.get("error") or ""),
      _run.get("error"))
check("A5 the job reports `partial` (the loss is visible)",
      job.get("status") == "partial", (job.get("status"), job.get("error")))
check("A6 the lost worker's subjob is NAMED in failed_subjobs",
      bool(job.get("failed_subjobs")) and all(
          ((job.get("subjobs") or {}).get(x) or {}).get("agent") == AID
          for x in (job.get("failed_subjobs") or [])), job.get("failed_subjobs"))

# ---- B. the happy path is unchanged -----------------------------------------
JM.JOBS._run_agent = _ok
try:
    JOK = make_job("5bcbd96fab5c successful job")
    JM.JOBS.dispatch(JOK)
    job2 = wait_done(JOK)
finally:
    JM.JOBS._run_agent = _real_agent

_run2 = (job2.get("runs") or {}).get(AID) or {}
check("B1 a successful run-mode job still closes `done`", job2.get("status") == "done",
      (job2.get("status"), job2.get("error")))
check("B2 and records the worker `done`", _run2.get("state") == "done", _run2)
check("B3 and names no failed subjob", not (job2.get("failed_subjobs") or []),
      job2.get("failed_subjobs"))

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
