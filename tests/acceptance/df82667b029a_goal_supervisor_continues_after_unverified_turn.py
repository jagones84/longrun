#!/usr/bin/env python3
"""df82667b029a — goal supervisor continues after unverified turn

WHY: a failed goal audit only left `status=active`; nothing restarted the
worker, and the default goal judge was optional/fail-open.

Run: python3 tests/acceptance/df82667b029a_goal_supervisor_continues_after_unverified_turn.py
"""
import os
import inspect
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="goal-supervisor-")
for _key in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "GOALS_DIR",
             "GRAPH_DIR", "RUNS_DIR", "EDITS_DIR", "THREADS_DIR", "COSTS_DIR"):
    os.environ["LONGRUN_" + _key] = os.path.join(TMP, _key.lower())
    os.makedirs(os.environ["LONGRUN_" + _key], exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import httpapi as H  # noqa: E402
from longrun.core import api_v02 as API  # noqa: E402
from longrun.plan import goal as G  # noqa: E402
from longrun.plan import taskgraph as TG  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


SID = "goal-supervisor-test"
G.start(SID, "make the requested artifact")
_graph = TG.ensure(SID, session_id=SID, goal="make the requested artifact")
_node = TG.add_node(_graph, "Create the artifact", status="done",
                    evidence="I created it.")
TG.save(_graph)

_real_cfg = G.verify_config
_real_judge = G._check_judge
_real_acceptance = G._check_acceptance
try:
    G.verify_config = lambda: {"acceptance": False, "judge": True,
                               "judge_model": ""}
    G._check_judge = lambda *a, **k: None
    _unknown = G.verify(SID)
    check("an unavailable goal judge is UNKNOWN, never a passing verdict",
          _unknown["verified"] is False
          and any("judge" in x.lower() for x in _unknown["missing"]), _unknown)

    G._check_judge = lambda *a, **k: {"ok": False, "missing": ["the artifact is absent"]}
    _failed = G.verify(SID)
    check("a negative goal judge names what is still missing",
          _failed["verified"] is False
          and any("artifact is absent" in x for x in _failed["missing"]), _failed)

    G._check_judge = lambda *a, **k: {"ok": True, "missing": []}
    _passed = G.verify(SID)
    check("only the independent goal judge can pass this configured goal",
          _passed["verified"] is True, _passed)

    G.verify_config = lambda: {"acceptance": True, "judge": False,
                               "judge_model": ""}
    G._check_acceptance = lambda *a, **k: None
    _no_oracle = G.verify(SID)
    check("plan evidence alone cannot complete a goal without an independent check",
          _no_oracle["verified"] is False
          and any("no independent" in x for x in _no_oracle["missing"]), _no_oracle)
    _no_verifier = G.continue_after_verification(SID, max_rounds=10)
    check("a complete goal with no configured verifier pauses with a clear reason",
          _no_verifier.get("reason") == "no_verifier"
          and (G.load(SID) or {}).get("status") == "paused"
          and "no goal-level verifier" in (G.load(SID) or {}).get("note", ""),
          _no_verifier)
finally:
    G.verify_config = _real_cfg
    G._check_judge = _real_judge
    G._check_acceptance = _real_acceptance

# A failed audit schedules the next run with its missing-evidence reason. Normal
# turn verification is not involved in the outer goal loop.
#
# 2026-12-12 (operator: "con `_goal_verify` assente, `continue_after_verification`
# dovrebbe fermarsi subito con `human.ask`, non rischedulare"): auto-continue is now
# reachable ONLY while the plan still has OPEN steps. A COMPLETE plan with an
# unverified goal stops and asks instead (that scenario is added below), so this
# one drives an INCOMPLETE plan — one open step is added.
G.start(SID, "make the requested artifact")
_auto_graph = TG.load(SID)
TG.add_node(_auto_graph, "Still-open step")
TG.save(_auto_graph)
G.verify_config = lambda: {"acceptance": False, "judge": True, "judge_model": ""}
G._check_judge = lambda *a, **k: None
G.verify(SID)
_started = []
_real_start_goal_turn = H.start_goal_turn
try:
    H.start_goal_turn = lambda sid, model=None, automatic=False: (
        _started.append((sid, automatic)) or "next-turn")
    _decision = H._continue_goal_after_turn(
        {"id": SID}, True,
        result={"meta": {"goal_incomplete": True, "reason": "no_progress"}})
finally:
    H.start_goal_turn = _real_start_goal_turn
    G.verify_config = _real_cfg
check("an unverified active goal immediately starts another goal turn",
      _started == [(SID, True)] and _decision.get("continue") is True,
      {"started": _started, "decision": _decision})

_started.clear()
try:
    H.start_goal_turn = lambda sid, model=None, automatic=False: (
        _started.append((sid, automatic)) or "unexpected")
    _stopped = H._continue_goal_after_turn(
        {"id": SID}, True,
        result={"meta": {"goal_incomplete": True, "reason": "user_stop"}})
finally:
    H.start_goal_turn = _real_start_goal_turn
check("operator Stop does not auto-restart the goal",
      not _started and _stopped.get("continue") is False, _stopped)

_completed = G.complete(SID, "independent verification passed")
_started.clear()
try:
    H.start_goal_turn = lambda sid, model=None, automatic=False: (
        _started.append((sid, automatic)) or "unexpected")
    _done = H._continue_goal_after_turn({"id": SID}, True, result={})
finally:
    H.start_goal_turn = _real_start_goal_turn
check("a completed goal is terminal and is never auto-restarted",
      _completed.get("status") == "completed" and not _started
      and _done.get("continue") is False, _done)
_feedback = H._resume_message(
    "make the report", {"missing": ["acceptance command still fails"]}, automatic=True)
check("the next outer goal run receives the verifier's exact missing evidence",
      "acceptance command still fails" in _feedback
      and "goal verifier" in _feedback.lower(), _feedback)
_worker_src = inspect.getsource(H._start_chat_worker)
check("the detached worker schedules the outer loop only after releasing its lock",
      "_continue_goal_after_turn(" in _worker_src
      and _worker_src.index("_lock.release()") < _worker_src.index(
          "_continue_goal_after_turn("))

# The automatic retry cap is not a success signal and can be reset by an
# operator's explicit resume.
SID_CAP = "goal-supervisor-cap"
G.start(SID_CAP, "finish within the retry cap")
G.verify_config = lambda: {"acceptance": False, "judge": True, "judge_model": ""}
G._check_judge = lambda *a, **k: {"ok": False, "missing": ["one check is still red"]}
TG.ensure(SID_CAP, session_id=SID_CAP, goal="finish within the retry cap")
_cap_graph = TG.load(SID_CAP)
_cap_node = TG.add_node(_cap_graph, "Run the check", status="done",
                        evidence="check output captured")
# 2026-12-12 (operator): keep the plan INCOMPLETE so the retry cap stays reachable —
# a COMPLETE plan would now stop as `goal_unverified` instead of reserving retries.
TG.add_node(_cap_graph, "Still-open step")
TG.save(_cap_graph)
G.verify(SID_CAP)
_first = G.continue_after_verification(SID_CAP, max_rounds=1,
                                       reason="goal_verification_incomplete")
_capped = G.continue_after_verification(SID_CAP, max_rounds=1,
                                        reason="goal_verification_incomplete")
# 2026-12-12 (operator): this scenario now drives an INCOMPLETE plan, so the
# verifier's concrete gap is the still-open step (the goal judge runs only on a
# COMPLETE plan) — the pause note must carry THAT gap, not the old judge message.
check("retry cap pauses as incomplete instead of completing the goal",
      _first.get("continue") is True
      and _capped.get("reason") == "max_auto_rounds"
      and (G.load(SID_CAP) or {}).get("status") == "paused"
      and "the plan is not complete" in (G.load(SID_CAP) or {}).get("note", ""),
      {"first": _first, "capped": _capped})
_resumed = G.resume(SID_CAP)
check("explicit resume resets the automatic retry cap",
      _resumed.get("status") == "active" and _resumed.get("auto_rounds") == 0,
      _resumed)
G.verify_config = _real_cfg
G._check_judge = _real_judge

# 2026-12-13 (operator: "after a goal if not achieved the LLM shall continue …
# never go out of run (doing nothing) when the goal is achieved"): a COMPLETE plan
# whose goal the independent check did NOT verify is NOT a stop. The verifier's gap
# is WORK, so the supervisor starts the NEXT goal turn instead of pausing to ask —
# the ASK is reserved for the no-verifier case asserted above.
SID_UNVERIFIED = "goal-unverified-complete"
G.start(SID_UNVERIFIED, "finish the unverifiable goal")
_unv_graph = TG.ensure(SID_UNVERIFIED, session_id=SID_UNVERIFIED,
                       goal="finish the unverifiable goal")
TG.add_node(_unv_graph, "Only step", status="done", evidence="output captured")
TG.save(_unv_graph)
G.verify_config = lambda: {"acceptance": False, "judge": True, "judge_model": ""}
G._check_judge = lambda *a, **k: {"ok": False,
                                  "missing": ["the artifact is still missing"]}
G.verify(SID_UNVERIFIED)
_unv_started = []
try:
    H.start_goal_turn = lambda sid, model=None, automatic=False: (
        _unv_started.append((sid, automatic)) or "next-turn")
    _unv_decision = H._continue_goal_after_turn({"id": SID_UNVERIFIED}, True,
                                                 result={})
finally:
    H.start_goal_turn = _real_start_goal_turn
    G.verify_config = _real_cfg
    G._check_judge = _real_judge
check("a complete-but-unverified goal CONTINUES (never asks, never pauses)",
      _unv_decision.get("continue") is True
      and not _unv_decision.get("ask")
      and (G.load(SID_UNVERIFIED) or {}).get("status") == "active"
      and _unv_started == [(SID_UNVERIFIED, True)],
      {"decision": _unv_decision, "started": _unv_started})

# The operator's Verify action enters the same outer loop on a negative verdict.
SID_MANUAL = "goal-manual-verification"
G.start(SID_MANUAL, "finish the manual verification task")
G.verify_config = lambda: {"acceptance": False, "judge": True, "judge_model": ""}
G._check_judge = lambda *a, **k: None
_manual_started = []
try:
    H.start_goal_turn = lambda sid, model=None, automatic=False: (
        _manual_started.append((sid, automatic)) or "manual-retry")
    _code, _manual_out = API._goal_action({"session": SID_MANUAL, "action": "verify"})
finally:
    H.start_goal_turn = _real_start_goal_turn
    G.verify_config = _real_cfg
    G._check_judge = _real_judge
check("manual goal verification failure re-enters the goal loop",
      _code == 200 and _manual_out.get("verified") is False
      and _manual_started == [(SID_MANUAL, True)], _manual_out)
_goal_action_src = inspect.getsource(API._goal_action)
check("manual verification calls the public goal-supervisor entry point",
      hasattr(H, "continue_goal_after_turn")
      and "httpapi.continue_goal_after_turn(" in _goal_action_src)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
