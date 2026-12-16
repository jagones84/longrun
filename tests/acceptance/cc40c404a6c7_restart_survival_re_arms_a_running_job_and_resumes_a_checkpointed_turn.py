#!/usr/bin/env python3
"""cc40c404a6c7 — restart survival: a running job is RE-ARMED and a checkpointed
turn resumes (operator, 2026-12-16: *"in all cases the runs shall survive
restarts"*).

Before: `JOBS.reconcile()` turned every still-`running` job `error`
`interrupted by restart` and re-dispatched nothing (J5 died at 17:45 and was
terminally failed). And a job worker's turn wrote no durable turn checkpoint, so
`inflight.recover()` had nothing to continue.

Contract:
  A) a `running` job is re-armed: status back to dispatchable, re-dispatched,
     its running runs/subjobs back to a resumable state, and a
     `resumed_after_restart` marker records it honestly — never `error`;
  B) a job that ended for a REAL reason (`error` with a real reason) is never
     re-armed;
  C) the re-armed job OWNS its worker's turn: that session's stale checkpoint
     is dropped, so boot's `inflight.recover()` cannot deliver the same work
     twice;
  D) `inflight.recover()` resumes a checkpointed turn (the turnstate branch);
  E) a deliberately-stopped session (old stop marker) is NOT resumed;
  F) a second `recover()` for the SAME interruption delivers nothing again.

Deterministic: no model, no server, no network.
Run: python3 tests/acceptance/cc40c404a6c7_restart_survival_re_arms_a_running_job_and_resumes_a_checkpointed_turn.py
"""
import json
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="restart-survival-")
for k, v in {
    "LONGRUN_DATA_DIR": os.path.join(TMP, "data"),
    "LONGRUN_JOBS_FILE": os.path.join(TMP, "jobs.json"),
    "LONGRUN_AGENTS_FILE": os.path.join(TMP, "agents.json"),
    "LONGRUN_SESSIONS_DIR": os.path.join(TMP, "sessions"),
    "LONGRUN_CONFIG_DIR": os.path.join(TMP, "cfg"),
    "LONGRUN_GRAPH_DIR": os.path.join(TMP, "graphs"),
    "LONGRUN_DB": os.path.join(TMP, "events.db"),
}.items():
    os.environ[k] = v
for d in ("data", "sessions", "cfg", "graphs"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import agents as A          # noqa: E402
from longrun.core import inflight as IF        # noqa: E402
from longrun.core import turnstate as TS       # noqa: E402
from longrun.memory import stores              # noqa: E402
from longrun.orchestrate import jobs as J      # noqa: E402

# Isolate the durable checkpoints and the inflight cursors in the temp home.
TS._DIR = os.path.join(TMP, "turnstate")
IF.INFLIGHT = os.path.join(TMP, "inflight_turns.json")
IF.RESUMED = os.path.join(TMP, "inflight_resumed.json")
IF.STOP_MARK = os.path.join(TMP, "last_stop.json")

checks = []


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


JOBS = J.JOBS
JOBS._run = lambda jid: None      # the re-dispatch must not spawn a real worker
J._REARMED.clear()                # module-global: another run in this process

SESS_JOB = "sessjob1"
SESS_CHAT = "sesschat1"
SESS_STOP = "sessstop1"

# The job worker's session has an agent record, so the job can resolve it.
WORKER = A.REGISTRY.designate(SESS_JOB, name="Worker", role="builder")["agent"]["id"]

# ---- fixtures: a job killed mid-run + two checkpointed turns ---------------
J._save({"seq": 2, "jobs": {
    "J1": {"id": "J1", "n": 1, "status": "running", "aim": "ship it",
           "blocked_by": [], "agents": [WORKER],
           "runs": {WORKER: {"state": "running", "started": 1.0}},
           "subjobs": {"J1.1": {"id": "J1.1", "agent": WORKER,
                                 "status": "running"}}},
    "J2": {"id": "J2", "n": 2, "status": "error", "aim": "real failure",
           "error": "provider 500", "blocked_by": [], "agents": [WORKER],
           "runs": {WORKER: {"state": "failed", "error": "provider 500"}},
           "subjobs": {}},
}})
TS.begin(SESS_JOB, iters=2, work_steps=1)     # killed mid-turn (crash)
IF.begin(SESS_JOB)                            # ...and its inflight cursor too
TS.begin(SESS_CHAT, iters=4, work_steps=3)
TS.park(SESS_CHAT)                            # parked by a clean drain

# ---- A: the running job is RE-ARMED, never failed --------------------------
_dispatched = []
_orig_dispatch = JOBS.dispatch


def _record_dispatch(jid):
    _dispatched.append(jid)
    return _orig_dispatch(jid)      # the REAL dispatch: it sets the status


JOBS.dispatch = _record_dispatch
try:
    n = JOBS.reconcile()
finally:
    JOBS.dispatch = _orig_dispatch
j1 = (J._load().get("jobs") or {}).get("J1") or {}
check("A1 a running job is re-armed, not turned into an error",
      n == 1 and j1.get("status") != "error" and not j1.get("error"), j1)
check("A2 the re-armed job was re-dispatched exactly once",
      _dispatched == ["J1"] and j1.get("status") == "running",
      (_dispatched, j1.get("status")))
check("A3 a 'resumed after restart' marker records it honestly",
      (j1.get("resumed_after_restart") or {}).get("at")
      and "restart" in str((j1.get("resumed_after_restart") or {}).get("reason")),
      j1.get("resumed_after_restart"))
check("A4 its running worker record is resumable again (no failed mark)",
      ((j1.get("runs") or {}).get(WORKER) or {}).get("state") == "pending"
      and not ((j1.get("runs") or {}).get(WORKER) or {}).get("error"),
      (j1.get("runs") or {}).get(WORKER))
check("A5 its running subjob is resumable again",
      ((j1.get("subjobs") or {}).get("J1.1") or {}).get("status") == "pending",
      (j1.get("subjobs") or {}).get("J1.1"))

# ---- B: a genuinely failed job is never re-armed ---------------------------
j2 = (J._load().get("jobs") or {}).get("J2") or {}
check("B1 a job that failed for a real reason is left alone",
      j2.get("status") == "error" and j2.get("error") == "provider 500", j2)
_dispatched.clear()
check("B2 a second reconcile() re-arms nothing (idempotent)",
      JOBS.reconcile() == 0 and not _dispatched, _dispatched)

# ---- C: the re-armed job OWNS its worker turn (no double delivery) --------
check("C1 the worker session's stale checkpoint is dropped by the re-arm",
      TS.load(SESS_JOB) is None, TS.load(SESS_JOB))
check("C1b its inflight cursor is dropped too (no second resume)",
      SESS_JOB not in IF.snapshot(), IF.snapshot())

# ---- D/E/F: boot recovery of the checkpointed sessions ---------------------
seen = []
_orig_continue = IF._continue_turnstate
IF._continue_turnstate = lambda s, st: seen.append((s, dict(st)))  # noqa: E731
try:
    rep = IF.recover(window_secs=60,
                     load=lambda s: {"id": s, "messages": []},
                     active=lambda s: False,
                     deliver=lambda s, t: seen.append((s, t)))
    for _ in range(50):
        if seen:
            break
        time.sleep(0.1)
    check("D1 the checkpointed turn is resumed",
          SESS_CHAT in (rep.get("resumed") or []), rep)
    check("D2 the continuation carries the turn's counters",
          any(s == SESS_CHAT and (st.get("iters") == 4)
              for s, st in seen), seen)
    check("C2 the re-armed job's own session is NOT resumed a second time",
          SESS_JOB not in (rep.get("resumed") or []), rep)

    # F: the SAME interruption must not be delivered twice.
    seen.clear()
    rep2 = IF.recover(window_secs=60,
                      load=lambda s: {"id": s, "messages": []},
                      active=lambda s: False,
                      deliver=lambda s, t: seen.append((s, t)))
    time.sleep(0.3)
    check("F1 a second recover() for the same interruption delivers nothing",
          SESS_CHAT not in (rep2.get("resumed") or []) and not seen,
          (rep2, seen))

    # E: a deliberate stop (old marker) is a closure, never a resume.
    TS.begin(SESS_STOP, iters=1)
    TS.park(SESS_STOP)
    with open(IF.STOP_MARK, "w", encoding="utf-8") as fh:
        json.dump({"ts": time.time() - 1000, "reason": "signal:15"}, fh)
    seen.clear()
    rep3 = IF.recover(window_secs=60,
                      load=lambda s: {"id": s, "messages": []},
                      active=lambda s: False,
                      deliver=lambda s, t: seen.append((s, t)))
    check("E1 a deliberately stopped session is NOT resumed",
          rep3.get("stopped") is True
          and SESS_STOP not in (rep3.get("resumed") or [])
          and not seen, rep3)
finally:
    IF._continue_turnstate = _orig_continue

print("---")
print("%d/%d PASS" % (sum(checks), len(checks)))
sys.exit(0 if all(checks) else 1)
