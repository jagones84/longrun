#!/usr/bin/env python3
"""job_state_resuming_overlay_20261230 — a live resuming session must not read `failed`.

Register 20261230-1851: jobs J67 (A43) and J66 (A10) reported status=partial with
runs[...].state='failed' and error '6 open step(s): ...' WHILE sessions.lifecycle
also reported status=running with fresh tool calls 88s after the job's `ended`.
An orchestrator that trusted job.get/job.wait re-dispatched the same work.

Locked here (drives `jobs.live_overlay`, the READ model):
  A a failed attempt whose session is STILL LIVE reads `resuming` (run, subjob, job),
    the attempt verdict is preserved under attempt_state/attempt_status, and the
    live session id is exposed;
  B a failed attempt whose session is IDLE reads exactly as before — no failure is
    ever suppressed;
  C a healthy job (no failed attempt) is returned unchanged and the store is never
    mutated by the read model;
  D `JOBS.read(jid)` is the door that applies the overlay (exercised on the REAL
    door, not a stub);
  E the overlay is BOUNDED (evolve.review 2026-12-30): a `done` job is never
    resurrected, and a failed attempt past `limits.job_resuming_window_secs` reads
    failed again even on a busy session.

Run: python3 tests/acceptance/ec4c85d6484b_job_state_resuming_overlay_20261230.py
"""
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="job-resuming-")
os.environ["LONGRUN_DATA_HOME"] = os.path.join(TMP, "home")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(TMP, "jobs.json")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
os.environ["LONGRUN_TEAMS_FILE"] = os.path.join(TMP, "teams.json")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_OPTIMIZER"] = "0"
for _d in ("data", "cfg", "graphs"):
    os.makedirs(os.path.join(TMP, _d), exist_ok=True)
if os.path.join(REPO, "src") not in sys.path:
    sys.path.insert(0, os.path.join(REPO, "src"))

FAILED, CHECKS = [], []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" :: %s" % str(detail)[:200]) if detail else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


from longrun.orchestrate import jobs as J  # noqa: E402
from longrun.agent import agents as A  # noqa: E402
from longrun.core import events as E  # noqa: E402

# a worker agent whose session is 'sess_live'
W = A.REGISTRY.designate("sess_live", name="W", role="builder")["agent"]

# 20261230-1851 hardening: the overlay fires only while the failed attempt is FRESH
# (`ended` inside `limits.job_resuming_window_secs`), so the fixture carries the
# `ended` a real record always has (no timestamp = not fresh: fail closed).
ENDED = time.time()
FAILED_JOB = {
    "id": "J9", "status": "partial",
    "runs": {W["id"]: {"state": "failed", "error": "6 open step(s): x",
                       "ended": ENDED}},
    "subjobs": {"J9.1": {"id": "J9.1", "agent": W["id"], "status": "failed",
                         "error": "6 open step(s): x", "ended": ENDED}},
}

_orig_turn_active = E.turn_active
E.turn_active = lambda sid: True
try:
    # A: session LIVE -> the read model says resuming, verdict preserved
    out = J.live_overlay(FAILED_JOB)
    check("A1 a failed run on a LIVE session reads resuming",
          out["runs"][W["id"]]["state"] == "resuming", out["runs"][W["id"]])
    check("A2 the attempt verdict is preserved",
          out["runs"][W["id"]]["attempt_state"] == "failed")
    check("A3 the live session id is exposed",
          out["runs"][W["id"]]["live_session"] == "sess_live")
    check("A4 the subjob reads resuming too",
          out["subjobs"]["J9.1"]["status"] == "resuming", out["subjobs"]["J9.1"])
    check("A5 the job reads resuming with the attempt status kept",
          out["status"] == "resuming" and out["attempt_status"] == "partial",
          {k: out.get(k) for k in ("status", "attempt_status", "resuming")})
    check("A6 the error text is untouched",
          out["runs"][W["id"]]["error"] == "6 open step(s): x")
    check("A7 the store was never mutated",
          FAILED_JOB["status"] == "partial"
          and FAILED_JOB["runs"][W["id"]]["state"] == "failed")

    # B: session IDLE -> exactly as before (no failure suppressed)
    E.turn_active = lambda sid: False
    out2 = J.live_overlay(FAILED_JOB)
    check("B1 a failed run on an IDLE session stays failed",
          out2["runs"][W["id"]]["state"] == "failed", out2["runs"][W["id"]])
    check("B2 the job keeps its partial verdict", out2["status"] == "partial", out2["status"])
    check("B3 no resuming key is added", "resuming" not in out2, sorted(out2)[:6])

    # C: a healthy job is returned unchanged
    E.turn_active = lambda sid: True
    healthy = {"id": "J10", "status": "done",
               "runs": {W["id"]: {"state": "done", "result": "finished"}}, "subjobs": {}}
    check("C1 a healthy job is untouched even on a live session",
          J.live_overlay(healthy) == healthy)

    # E: the overlay is BOUNDED — never resurrect a delivered job, never keep an
    #    OLD failure `resuming` because the agent's session is busy elsewhere.
    gone = dict(FAILED_JOB, status="done")
    check("E1 a `done` job is never resurrected by a busy session",
          J.live_overlay(gone)["status"] == "done", J.live_overlay(gone)["status"])
    stale = {"id": "J12", "status": "partial", "runs": {W["id"]: {
        "state": "failed", "error": "6 open step(s): x",
        "ended": time.time() - 7200.0}}, "subjobs": {}}
    check("E2 an OLD failed attempt reads failed even on a busy session",
          J.live_overlay(stale)["runs"][W["id"]]["state"] == "failed",
          J.live_overlay(stale)["runs"][W["id"]])
    # a record with NO `ended` (an old store row) must fail closed, and a
    # far-FUTURE timestamp (clock skew / hand-edited store) must not stay
    # `resuming` forever.
    no_ts = {"id": "J13", "status": "partial", "runs": {W["id"]: {
        "state": "failed", "error": "6 open step(s): x"}}, "subjobs": {}}
    check("E3 no `ended` timestamp fails closed (stays failed)",
          J.live_overlay(no_ts)["runs"][W["id"]]["state"] == "failed",
          J.live_overlay(no_ts)["runs"][W["id"]])
    future = {"id": "J14", "status": "partial", "runs": {W["id"]: {
        "state": "failed", "error": "6 open step(s): x",
        "ended": time.time() + 7200.0}}, "subjobs": {}}
    check("E4 a far-future `ended` does not read resuming forever",
          J.live_overlay(future)["runs"][W["id"]]["state"] == "failed",
          J.live_overlay(future)["runs"][W["id"]])
finally:
    E.turn_active = _orig_turn_active

# D: the REAL JOBS.read door applies the overlay (only `get` is stubbed)
_orig_get = J.JOBS.get
try:
    J.JOBS.get = lambda jid=None: dict(FAILED_JOB, id="J11") if jid == "J11" else None
    E.turn_active = lambda sid: True
    got = J.JOBS.read("J11")
finally:
    J.JOBS.get = _orig_get
    E.turn_active = _orig_turn_active
check("D1 the REAL JOBS.read applies the resuming overlay on a live session",
      (got or {}).get("status") == "resuming", (got or {}).get("status"))
check("D2 the real JOBS.read door exists and is callable",
      callable(getattr(J.JOBS, "read", None)))

print("\n%d/%d checks passed" % (len(CHECKS) - len(FAILED), len(CHECKS)))
if FAILED:
    print("FAILED: " + ", ".join(FAILED))
    sys.exit(1)
