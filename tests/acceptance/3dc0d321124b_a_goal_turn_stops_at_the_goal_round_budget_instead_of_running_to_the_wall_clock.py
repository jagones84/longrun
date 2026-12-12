#!/usr/bin/env python3
"""3dc0d321124b — a goal turn stops at the goal round budget instead of running to the wall clock

WHY: measured live 2026-12-12 (operator: "architect session blocked … llm running doing
nothing"): the goal-mode arm of `keepgoing.decide` IGNORED the round cap, so only the wall
clock (`max_wall_secs`, 2 h) could end a goal turn. ONE turn on session `architect` ran 78
rounds / 64 steps / 11.8M tokens and closed "incomplete". A goal is still pursued past the
ORDINARY stops, but for at most `keepgoing_max × goal_round_mult` rounds: at that budget
the turn stops as `goal_budget` (typed, resumable), the goal stays ACTIVE and the
independent verdict records what is missing.

Deterministic: pure `keepgoing.decide`, isolated Longrun state, no model, no network.

Run: python3 tests/acceptance/3dc0d321124b_a_goal_turn_stops_at_the_goal_round_budget_instead_of_running_to_the_wall_clock.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="goal-budget-")
for _key in ("CONFIG_DIR", "SESSIONS_DIR", "GRAPH_DIR", "EDITS_DIR",
             "RUNS_DIR", "DATA_DIR", "THREADS_DIR", "COSTS_DIR"):
    os.environ["LONGRUN_" + _key] = os.path.join(TMP, _key)
    os.makedirs(os.environ["LONGRUN_" + _key], exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.plan import keepgoing  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


# Effective runtime config (isolated temp config dir ⇒ DEFAULTS).
_cfg = keepgoing.cfg()
_keepgoing_max = int(_cfg["keepgoing_max"])
_goal_cap = _keepgoing_max * int(_cfg.get("goal_round_mult", 2))
_now = 1000.0

# AT the goal round budget the turn STOPS with a typed reason instead of spinning to the
# wall clock (default goal_round_mult=2 ⇒ cap = keepgoing_max × 2).
_at_budget = keepgoing.decide(
    open_nodes=3, rounds=_goal_cap, stale=0, started=_now, now=_now,
    goal_mode=True, goal_complete=False)
check("a goal turn stops at the goal round budget",
      _at_budget["continue"] is False and _at_budget["reason"] == "goal_budget",
      _at_budget)

# One round BELOW the budget a goal still continues — no regression for a goal that is
# inside its budget (it is still pursued past the ordinary `keepgoing_max` stop).
_below_budget = keepgoing.decide(
    open_nodes=3, rounds=_goal_cap - 1, stale=0, started=_now, now=_now,
    goal_mode=True, goal_complete=False)
check("a goal still inside its budget continues",
      _below_budget["continue"] is True, _below_budget)

# The ORDINARY (non-goal) round cap is unchanged: at keepgoing_max it stops as `budget`,
# never as the goal-only `goal_budget`.
_ordinary = keepgoing.decide(
    open_nodes=3, rounds=_keepgoing_max, stale=0, started=_now, now=_now)
check("the ordinary round cap still stops as budget, not goal_budget",
      _ordinary["continue"] is False and _ordinary["reason"] == "budget"
      and _ordinary["reason"] != "goal_budget", _ordinary)

print("---")
_passed = sum(RESULTS)
print("3dc0d321124b: %d/%d PASS" % (_passed, len(RESULTS)))
sys.exit(0 if _passed == len(RESULTS) else 1)
