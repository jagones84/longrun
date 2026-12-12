#!/usr/bin/env python3
"""65f44a9b055c — a goal keeps running until the INDEPENDENT check passes, and closes for good once it is verified

WHY (operator, 2026-12-13): "after a goal if not achieved the LLM shall continue if
achieved shall stop … simply find the cause not making it continue when not achieved
and never go out of run (doing nothing, blocked) when the goal is achieved (verified)".

Measured live: a goal turn ended with "⚠ goal not verified" while the bar still read
"Goal active" and NOTHING was running — the harness stopped because the agent's own
task list looked complete, so the goal sat ACTIVE with no turn pursuing it. In the
opposite direction a VERIFIED goal could not close: `_effective_status` / `status()`
re-opened a completed+verified goal whenever an open todo remained, so the session
stayed in GOAL MODE for ever ("never goes out of run", doing nothing).

The rule this pin locks down, in ONE place — the independent check is the authority,
the task list is only the agent's claim:
  NOT verified ⇒ the goal is still being pursued: `continue_after_verification`
    CONTINUES (reserves a fresh auto-round) and the supervisor STARTS the next turn.
  VERIFIED     ⇒ the goal is DONE: `continue_after_verification` stops, and a
    completed+verified goal is FINAL — leftover open todos do not reopen it.
The ONE human ASK that remains is "no goal-level verifier is configured at all".

Offline and deterministic: real goal + taskgraph stores under a temp dir; the
supervisor is driven with `start_goal_turn` stubbed, so no turn and no model is used.

Run: python3 tests/acceptance/65f44a9b055c_a_goal_keeps_running_until_the_independent_check_passes_and_closes_for_good_once_it_is_verified.py
"""
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="goal-lifecycle-")
for _key in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "GOALS_DIR",
             "GRAPH_DIR", "RUNS_DIR", "EDITS_DIR", "THREADS_DIR", "COSTS_DIR"):
    os.environ["LONGRUN_" + _key] = os.path.join(TMP, _key.lower())
    os.makedirs(os.environ["LONGRUN_" + _key], exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import httpapi as H  # noqa: E402
from longrun.plan import goal as G  # noqa: E402
from longrun.plan import taskgraph as TG  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _goal(sid, *, verified, checks=None, missing=None):
    """A fresh session with a COMPLETE durable goal and a stored independent verdict."""
    if os.path.exists(G.path(sid)):
        os.remove(G.path(sid))
    TG.reset(sid)
    G.start(sid, "reach the verified objective")
    g = TG.load(sid) or TG.ensure(sid, session_id=sid, goal="reach the verified objective")
    TG.add_node(g, "the step", status="done", evidence="observed output")
    TG.save(g)
    rec = G.load(sid)
    rec["verification"] = {"verified": verified, "checks": checks or [],
                           "missing": missing or [], "at": round(time.time(), 3)}
    G.save(rec)
    return G.load(sid)


def _supervise(sid):
    """Drive the real supervisor with `start_goal_turn` stubbed (no turn, no model)."""
    started = []
    real = H.start_goal_turn
    try:
        H.start_goal_turn = lambda s, model=None, automatic=False: (
            started.append((s, automatic)) or "next-turn")
        decision = H._continue_goal_after_turn({"id": sid}, True, result={})
    finally:
        H.start_goal_turn = real
    return decision, started


# ---- A. NOT verified => the goal keeps going (a fresh turn) -------------------
SID = "goal-lifecycle-continue"
_goal(SID, verified=False, checks=[{"layer": "acceptance", "ok": False}],
      missing=["the acceptance check failed (exit 1): bash tests/check.sh"])
_decision, _started = _supervise(SID)
check("A1 a complete-but-UNVERIFIED goal continues",
      _decision.get("continue") is True, _decision)
check("A2 the supervisor STARTS the next goal turn (not a paused, idle goal)",
      _started == [(SID, True)], _started)
check("A3 the goal stays ACTIVE with the verifier's gaps carried forward",
      (G.load(SID) or {}).get("status") == "active" and bool(_decision.get("missing")),
      (G.load(SID), _decision))

# ---- B. VERIFIED => the goal stops, and never restarts ------------------------
SID_V = "goal-lifecycle-verified"
_goal(SID_V, verified=True, checks=[{"layer": "artefacts", "ok": True},
                                    {"layer": "judge", "ok": True}])
_decision_v, _started_v = _supervise(SID_V)
check("B1 a VERIFIED goal does NOT continue",
      _decision_v.get("continue") is False, _decision_v)
check("B2 no turn is started for a settled goal", not _started_v, _started_v)

# ---- C. a VERIFIED completion is FINAL (open todos do not reopen it) ----------
def _completed(sid, verified):
    _goal(sid, verified=verified, checks=[{"layer": "judge", "ok": bool(verified)}],
          missing=[] if verified else ["still missing"])
    G.complete(sid, "verified" if verified else "closed")
    g = TG.load(sid) or TG.ensure(sid)
    TG.add_node(g, "work opened AFTER the completion")
    TG.save(g)
    return G.status(sid)


_st_v = _completed("goal-lifecycle-final", True)
check("C1 a completed+VERIFIED goal with OPEN WORK stays COMPLETED (it never reopens)",
      _st_v.get("effective_status") == "completed", _st_v.get("effective_status"))
check("C2 its verified verdict is still what the operator sees",
      (_st_v.get("verification") or {}).get("verified") is True, _st_v.get("verification"))
_st_u = _completed("goal-lifecycle-reopen", False)
check("C3 a completed+UNVERIFIED goal with open work still reopens (no over-correction)",
      _st_u.get("effective_status") == "reopened", _st_u.get("effective_status"))

# ---- D. the ONE remaining ask: COMPLETE but no goal-level verifier at all -----
SID_NV = "goal-lifecycle-no-verifier"
_goal(SID_NV, verified=False, checks=[],
      missing=["no independent goal verification passed"])
_decision_nv, _started_nv = _supervise(SID_NV)
check("D1 with NO verifier configured the operator is ASKED, not rescheduled",
      _decision_nv.get("reason") == "no_verifier"
      and _decision_nv.get("continue") is False and not _started_nv,
      (_decision_nv, _started_nv))

print()
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
