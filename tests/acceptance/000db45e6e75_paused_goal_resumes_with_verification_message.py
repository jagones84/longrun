#!/usr/bin/env python3
"""000db45e6e75 — a goal paused after an execution error keeps going with the
verifier's message, and the no-verifier arm asks the operator

WHY: operator screenshot (2026-12-16): a goal sat `paused` + `not verified`
with no next run and no message to the agent. Root causes:
(1) `continue_after_verification(failed=True)` parked the goal until a manual
resume — a transient provider/tool error ended the pursuit with nothing
running. It now reserves a bounded auto-round like any unverified goal, so
the next turn carries the verifier's missing items (`_resume_message`).
(2) The `no_verifier` arm was documented (commit 9f653de7) as the ONE case
that asks the operator, and `httpapi` still checks `decision.get("ask")` —
but the arm never returned `ask`, so the HITL card was dead code and the
operator was never asked.

Run: python3 tests/acceptance/000db45e6e75_paused_goal_resumes_with_verification_message.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="goal-failed-resume-")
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


SID = "goal-failed-resume-test"
G.start(SID, "make the requested artifact")
_graph = TG.ensure(SID, session_id=SID, goal="make the requested artifact")
TG.add_node(_graph, "Create the artifact", status="done",
            evidence="I created it.")
TG.save(_graph)
_real_cfg = G.verify_config
_real_judge = G._check_judge
try:
    G.verify_config = lambda: {"acceptance": False, "judge": True,
                               "judge_model": ""}
    G._check_judge = lambda *a, **k: {"ok": False,
                                     "missing": ["the artifact is absent"]}
    G.verify(SID)
    # The supervisor sees the goal ACTIVE at turn end (a pause is what this
    # arm itself decides); the review's paused-pre-step contradicts the top
    # guard, so the real scenario is: active goal, failed turn.
    _dec = G.continue_after_verification(SID, max_rounds=10, failed=True)
    check("a failed goal turn reserves the next auto-round instead of parking",
          _dec.get("continue") is True
          and (G.load(SID) or {}).get("status") == "active", _dec)
    check("the continuation note names the execution error and the gap",
          "execution error" in (G.load(SID) or {}).get("note", "")
          and "artifact is absent" in (G.load(SID) or {}).get("note", ""),
          (G.load(SID) or {}).get("note"))
    _msg = H._resume_message("make the requested artifact",
                             (G.load(SID) or {}).get("verification"),
                             automatic=True)
    check("the next run carries the verifier's missing items to the agent",
          "artifact is absent" in _msg
          and "goal verifier" in _msg.lower(), _msg)
finally:
    G.verify_config = _real_cfg
    G._check_judge = _real_judge

# The no-verifier arm is the ONE case that asks the operator (commit 9f653de7
# intent; httpapi checks decision.get("ask")).
SID_NV = "goal-no-verifier-ask"
G.start(SID_NV, "finish the unverifiable goal")
_nv_graph = TG.ensure(SID_NV, session_id=SID_NV,
                      goal="finish the unverifiable goal")
TG.add_node(_nv_graph, "Only step", status="done", evidence="output captured")
TG.save(_nv_graph)
try:
    G.verify_config = lambda: {"acceptance": False, "judge": False,
                               "judge_model": ""}
    G.verify(SID_NV)
    _nv = G.continue_after_verification(SID_NV, max_rounds=10)
    check("the no-verifier arm asks the operator instead of pausing silently",
          _nv.get("reason") == "no_verifier" and _nv.get("ask") is True, _nv)
finally:
    G.verify_config = _real_cfg

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
