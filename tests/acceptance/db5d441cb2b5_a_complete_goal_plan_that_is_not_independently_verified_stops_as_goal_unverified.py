#!/usr/bin/env python3
"""db5d441cb2b5 — a complete goal plan that is not independently verified stops as goal_unverified

WHY: `keepgoing.decide` returned `goal_reached` as soon as the TASK LIST was
complete, with no regard for the durable goal's INDEPENDENT verdict, so a turn
closed announcing "✓ goal reached" over a "✕ not verified" badge (operator, live
screenshot 2026-12-12). Worse, `goal.continue_after_verification` auto-started
another goal turn on a complete-but-unverified plan, spinning the same
unverifiable goal instead of stopping to ask the human.

Covers:
  A keepgoing.decide — in goal mode a complete plan whose goal is NOT verified
    stops as `goal_unverified`, and as `goal_reached` only when it IS verified
    (no regression); an incomplete goal plan still keeps working
  B goal.continue_after_verification — a COMPLETE plan whose goal the independent
    check did not verify stops (continue False, reason `goal_unverified`, ask the
    human) instead of rescheduling, driven through the real plan + goal store

Deterministic and offline: the plan and the goal record are driven through their
real stores against temp dirs; no model, no network, no server.

Run: python3 tests/acceptance/db5d441cb2b5_a_complete_goal_plan_that_is_not_independently_verified_stops_as_goal_unverified.py
"""
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="goal-unverified-")
for _key in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "GOALS_DIR",
             "GRAPH_DIR", "RUNS_DIR", "EDITS_DIR", "THREADS_DIR", "COSTS_DIR"):
    os.environ["LONGRUN_" + _key] = os.path.join(TMP, _key.lower())
    os.makedirs(os.environ["LONGRUN_" + _key], exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.plan import keepgoing  # noqa: E402
from longrun.plan import goal as G  # noqa: E402
from longrun.plan import taskgraph as TG  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# ---- A. keepgoing.decide: the LIST's verdict is not the GOAL's ----------------
_now = time.time()
_unverified = keepgoing.decide(0, 0, 0, _now, goal_mode=True,
                               goal_complete=True, goal_verified=False)
check("A1 a complete plan whose goal is NOT verified stops as goal_unverified",
      _unverified == {"continue": False, "reason": "goal_unverified"}, _unverified)

_verified = keepgoing.decide(0, 0, 0, _now, goal_mode=True,
                             goal_complete=True, goal_verified=True)
check("A2 the SAME complete plan with a verified goal stops as goal_reached",
      _verified.get("reason") == "goal_reached"
      and _verified.get("continue") is False, _verified)

# A goal turn with an INCOMPLETE plan is still pursuing the goal (no regression).
_incomplete = keepgoing.decide(2, 0, 0, _now, goal_mode=True,
                               goal_complete=False, goal_verified=False)
check("A3 an incomplete goal plan keeps working",
      _incomplete.get("continue") is True, _incomplete)


# ---- B. goal.continue_after_verification: STOP, do not reschedule -------------
SID = "goal-unverified-stop"
G.start(SID, "make the requested artifact")
_graph = TG.ensure(SID, session_id=SID, goal="make the requested artifact")
TG.add_node(_graph, "Create the artifact", status="done",
            evidence="cmd=make output=ok exit=0")
TG.save(_graph)
check("B1 the plan (every step done WITH evidence) reads complete",
      G.progress(SID)["complete"] is True, G.progress(SID))

# The INDEPENDENT check ran and FAILED on a real gap: an acceptance layer exists,
# so this must reach the stop-and-ask branch — never the `no_verifier` one.
_rec = G.load(SID)
_rec["verification"] = {
    "verified": False,
    "checks": [{"layer": "acceptance", "ok": False}],
    "missing": ["the acceptance check failed (exit 1): bash tests/check.sh"],
    "at": round(time.time(), 3),
}
G.save(_rec)

_decision = G.continue_after_verification(SID)
check("B2 a complete-but-unverified goal does NOT continue",
      _decision.get("continue") is False, _decision)
check("B3 it stops as goal_unverified and ASKS the human",
      _decision.get("reason") == "goal_unverified"
      and _decision.get("ask") is True, _decision)
check("B4 the goal is paused and keeps the gaps for the operator",
      (G.load(SID) or {}).get("status") == "paused"
      and "NOT verified" in ((G.load(SID) or {}).get("note") or ""),
      G.load(SID))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
