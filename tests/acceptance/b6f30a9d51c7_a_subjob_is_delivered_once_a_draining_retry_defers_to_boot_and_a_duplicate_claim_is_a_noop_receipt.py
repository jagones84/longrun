#!/usr/bin/env python3
"""b6f30a9d51c7 — a subjob is DELIVERED ONCE.

Deterministic — no model, no server, no network. Regression for the live
double-dispatch of 2026-12-31 (session 0503fade9ec5, subjob J91.1):

  `deploy/longrun-stale-restart.sh` restarted the unit at 18:44:35; the
  pre-restart worker turn PARKED at the drain boundary (18:44:43), the dispatch
  RETRY loop re-dispatched the subjob ("Resume subjob J91.1 …") on the OLD process
  (18:44:44) where it parked again at 0 iterations — a spurious `TURN.0.0s` beside
  the boot delivery — and boot's `reconcile()` delivered the real work (18:44:51).
  Two deliveries for one unit of work.

Contract:
  A) a DRAINING process starts NO turn: `_one_impl` returns without calling
     `_run_agent` and leaves run/subjob `running` (never `failed`) — the exact
     state `reconcile()` re-arms on boot;
  B) the ordinary retry path is UNCHANGED (BLOCKED -> "Resume subjob …" -> DONE);
  C) a second delivery of the SAME (job, subjob, attempt) is a no-op announced as
     a `job.subjob.duplicate` receipt — never a second run;
  D) `_run` does NOT close a job while draining (it is left `running` to re-arm).
"""
import json
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

TMP = tempfile.mkdtemp(prefix="sf-dedup-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(TMP, "jobs.json")

checks = []


def check(name, passed, detail=""):
    checks.append(bool(passed))
    print(("PASS " if passed else "FAIL ") + name
          + ((" :: " + str(detail)) if (detail and not passed) else ""))


from longrun.core import server as _server  # noqa: E402,F401
from longrun.core import shutdown as _shutdown  # noqa: E402
from longrun.orchestrate import jobs as JOBS_MOD  # noqa: E402
from longrun.orchestrate import receipts as RECEIPTS  # noqa: E402

STORE = JOBS_MOD.JOBS_FILE
_orig_agent = JOBS_MOD.JOBS._run_agent


def _write_store(jobs):
    with open(STORE, "w", encoding="utf-8") as fh:
        json.dump({"seq": 1, "jobs": jobs}, fh)


def _job(jid):
    return (JOBS_MOD._load().get("jobs") or {}).get(jid) or {}


def _seed(jid):
    """A `mode=run` job with ONE worker A1 and ONE subjob <jid>.1, all pending."""
    _write_store({jid: {"id": jid, "status": "running", "goal": "g " + jid, "mode": "run",
                        "agents": ["A1"], "assigned_by": "",
                        "runs": {"A1": {"state": "pending"}},
                        "subjobs": {jid + ".1": {"id": jid + ".1", "agent": "A1",
                                                 "status": "pending", "deps": [],
                                                 "assignment": "do the thing"}}}})


def _run_one(jid):
    return JOBS_MOD.JOBS._one_impl(jid, "A1", "sid-" + jid, "Delegate " + jid + ".1",
                                   None, jid + ".1")


# B: the ordinary retry path is unchanged (regression guard for the drain gate).
# Each section uses its OWN job id: the durable receipt is keyed on
# (job, subjob, attempt), so reusing an id would make a later section collide.
_seed("J1")
_calls = []


def _retry_agent(sid, message, **kw):
    _calls.append(message)
    return "STATUS: BLOCKED: nope" if len(_calls) == 1 else "STATUS: DONE"


JOBS_MOD.JOBS._run_agent = _retry_agent
try:
    _run_one("J1")
finally:
    JOBS_MOD.JOBS._run_agent = _orig_agent
check("B1 a non-draining BLOCKED attempt is still retried with the 'Resume subjob' text",
      len(_calls) == 2 and "Resume subjob J1.1" in _calls[1], _calls)
check("B2 the retried subjob ends `done`",
      (_job("J1").get("subjobs", {}).get("J1.1") or {}).get("status") == "done",
      _job("J1").get("subjobs"))

# A: a draining process starts NO turn and leaves the subjob `running` (re-armable).
_seed("J2")
_calls_a = []
JOBS_MOD.JOBS._run_agent = lambda *a, **k: (_calls_a.append(a) or "STATUS: DONE")
_shutdown.request()
try:
    _run_one("J2")
finally:
    _shutdown.reset_requested()
    JOBS_MOD.JOBS._run_agent = _orig_agent
_jsa = _job("J2")
check("A1 a drain starts NO turn (the agent is never called)", _calls_a == [], _calls_a)
check("A2 the subjob and run stay `running` (re-armable), never `failed`",
      (_jsa.get("subjobs", {}).get("J2.1") or {}).get("status") == "running"
      and (_jsa.get("runs", {}).get("A1") or {}).get("state") == "running", _jsa)

# C: a duplicate (job, subjob, attempt) is a no-op with a receipt.
import longrun.core.events as _events_mod  # noqa: E402

_seed("J3")
_events = []
_orig_publish = _events_mod.publish
_events_mod.publish = lambda kind, **kw: (_events.append((kind, kw)) or {"kind": kind})
_calls_c = []
JOBS_MOD.JOBS._run_agent = lambda *a, **k: (_calls_c.append(a) or "STATUS: DONE")
_owned, _rec = RECEIPTS.claim_delivery("J3", "J3.1", 1)   # a FIRST lane claims attempt 1
try:
    _run_one("J3")                                          # a SECOND lane tries the same unit
finally:
    _events_mod.publish = _orig_publish
    JOBS_MOD.JOBS._run_agent = _orig_agent
check("C1 the first claim owns the unit", _owned is True and _rec.get("subjob") == "J3.1", _rec)
check("C2 a second delivery of the SAME unit starts NO run", _calls_c == [], _calls_c)
check("C3 it is announced as a `job.subjob.duplicate` receipt",
      any(k == "job.subjob.duplicate" for k, _ in _events), _events)

# D: `_run` leaves a draining job `running` (never closed as done/partial).
_seed("J4")
_orig_live = JOBS_MOD.JOBS._live_sessions
_orig_sched = JOBS_MOD.JOBS._schedule
_sched = {"n": 0}
JOBS_MOD.JOBS._live_sessions = lambda job: {"A1": "sid-J4"}
JOBS_MOD.JOBS._schedule = lambda *a, **k: _sched.__setitem__("n", _sched["n"] + 1)
from longrun.agent import agents as _agents_mod  # noqa: E402

_orig_list = _agents_mod.REGISTRY.list
_agents_mod.REGISTRY.list = lambda *a, **k: {"agents": [{"id": "A1", "session": "sid-J4",
                                                         "name": "A1"}]}
_shutdown.request()
try:
    JOBS_MOD.JOBS._run("J4")
finally:
    _shutdown.reset_requested()
    JOBS_MOD.JOBS._live_sessions = _orig_live
    JOBS_MOD.JOBS._schedule = _orig_sched
    _agents_mod.REGISTRY.list = _orig_list
_jsd = _job("J4")
check("D1 a draining run reached the scheduler", _sched["n"] == 1, _sched)
check("D2 the job is left `running`, not closed done/partial",
      _jsd.get("status") == "running", _jsd)

print("---")
print("%d/%d PASS" % (sum(checks), len(checks)))
sys.exit(0 if all(checks) else 1)
