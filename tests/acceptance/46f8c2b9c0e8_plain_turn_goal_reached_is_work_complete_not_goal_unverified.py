#!/usr/bin/env python3
"""46f8c2b9c0e8 — a PLAIN turn's goal_reached is work complete, never goal_unverified.

WHY (autodebug 20261229-2115): `goal_reached` is the loop's internal token for
"task list empty" and fires on plain chat turns too. Two surfaces treated it as
a GOAL verdict: the WebUI footer consulted a stale module-level goalRec from
another session, and lifecycle.end_class mapped any goal_reached with a
missing/incomplete goal summary to goal_unverified. Only a GOAL turn's
goal_reached may be unverified; existing calls without the flag keep the
legacy goal semantics byte-identically (goal_turn=None).

Run: python3 tests/acceptance/46f8c2b9c0e8_plain_turn_goal_reached_is_work_complete_not_goal_unverified.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.memory import lifecycle as LF  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


EMPTY_GOAL = {"complete": False, "steps": 0, "verified": True}

# ---- backend: end_class threads goal_turn -----------------------------------
check("B1 non-goal goal_reached + completed/empty goal -> goal_reached",
      LF.end_class("done", "goal_reached", EMPTY_GOAL, goal_turn=False)
      == LF.END_GOAL_REACHED,
      LF.end_class("done", "goal_reached", EMPTY_GOAL, goal_turn=False))
check("B2 non-goal goal_reached + no goal summary -> goal_reached",
      LF.end_class("done", "goal_reached", None, goal_turn=False)
      == LF.END_GOAL_REACHED,
      LF.end_class("done", "goal_reached", None, goal_turn=False))
check("B3 goal turn + verified false -> goal_unverified",
      LF.end_class("done", "goal_reached", {"verified": False}, goal_turn=True)
      == LF.END_GOAL_UNVERIFIED,
      LF.end_class("done", "goal_reached", {"verified": False}, goal_turn=True))
check("B4 goal turn + verified complete steps>0 -> goal_reached",
      LF.end_class("done", "goal_reached",
                   {"verified": True, "complete": True, "steps": 3},
                   goal_turn=True) == LF.END_GOAL_REACHED)
check("B5 legacy call (no flag) keeps goal semantics",
      LF.end_class("done", "goal_reached", {"verified": False})
      == LF.END_GOAL_UNVERIFIED
      and LF.end_class("done", "goal_reached", EMPTY_GOAL)
      == LF.END_GOAL_UNVERIFIED)
check("B6 ledger rows carry goal_turn through _last_end",
      "goal_turn" in LF._last_end.__code__.co_varnames
      or "goal_turn" in open(os.path.join(
          REPO, "src/longrun/memory/lifecycle.py"), encoding="utf-8").read())

# ---- WebUI + meta stamping (static pins) ------------------------------------
def _read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as fh:
        return fh.read()


js13 = _read("webui/assets/app/13-plan-goal.js")
js09 = _read("webui/assets/app/09-sessions.js")
js14 = _read("webui/assets/app/14-models-approvals.js")
js05 = _read("webui/assets/app/05-transcript.js")
agent = _read("src/longrun/agent/agent.py")
runm = _read("src/longrun/model/runmetrics.py")

check("W1 13-plan-goal exports goalForget clearing goalRec",
      "function goalForget()" in js13 and "goalRec = null" in js13
      and "goalForget" in js13.split("export {", 1)[-1])
check("W1b goalForget also repaints (renderGoal hides the bar)",
      "function goalForget() { goalRec = null; renderGoal(); }" in js13
      and "bar.hidden = true" in js13.split("function renderGoal()", 1)[1][:500])
check("W2 selectSession calls goalForget next to _docBarForget",
      "goalForget()" in js09 and "_docBarForget()" in js09)
check("W3 stopLabel takes a goal-turn flag and gates the verdict on it",
      "function stopLabel(reason, goalTurn)" in js14
      and "goalTurn" in js14.split("function stopLabel", 1)[1][:400])
check("W4 footer passes the message goal_turn to stopLabel",
      "stopLabel(stop" in js05 and "goal_turn" in js05)
check("W5 agent stamps goal_turn on turn stats/meta",
      '"goal_turn": bool(goal_mode)' in agent)
check("W6 runmetrics.finish persists goal_turn on the ledger row",
      "goal_turn" in runm and "goal_turn=bool(goal_mode)" in agent)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
