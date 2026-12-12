#!/usr/bin/env python3
"""d30b36cd0f7f — a complete-but-unverified goal KEEPS RUNNING, bounded

WHY (operator, 2026-12-12, screenshot of the turn footer):

    ⚠ goal not verified · turn took 2m 33s · 52 rounds · 40 steps · 2.73M tok
    "but you didnt keep running fix this error you shall not stop with goal not
     verified message … BY DESIGN!"

The turn had ALREADY been pursuing the goal for 52 rounds. The moment the task
list closed, `keepgoing.decide` returned `continue: False, reason: goal_unverified`
and the turn ended on the spot — the operator paid for the whole turn and got a
badge instead of another attempt at the verifier's gaps.

The contract pinned here:

  A `goal_unverified_rounds = N > 0` makes a COMPLETE plan whose goal is not
    verified CONTINUE, as `goal_unverified_retry`, until N rounds are spent; the
    (N+1)th evaluation stops as `goal_unverified`. A BOUND, never success.
  B `goal_unverified_rounds = 0` (the DEFAULT) keeps the old hard stop, so every
    caller that does not opt in — notably the cross-turn supervisor, which must ASK
    the human instead of rescheduling — is untouched.
  C a VERIFIED goal still stops as `goal_reached` whatever the bound is.
  D an INCOMPLETE plan is unaffected: it keeps working with no bound involved.

Offline and deterministic: pure calls into `longrun.plan.keepgoing`.

Run: python3 tests/acceptance/d30b36cd0f7f_a_complete_goal_plan_that_is_not_verified_keeps_running_for_a_bounded_number_of_rounds.py
"""
import os
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.plan import keepgoing  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


NOW = time.time()
BOUND = 4


def decide(rounds, verified=False, complete=True, bound=BOUND):
    return keepgoing.decide(0, rounds, 0, NOW, goal_mode=True,
                            goal_complete=complete, goal_verified=verified,
                            goal_unverified_rounds=bound)


# ---- A. the turn no longer dies on the badge --------------------------------
_d0 = decide(0)
check("A1 round 0 of a complete-but-unverified goal CONTINUES",
      _d0 == {"continue": True, "reason": "goal_unverified_retry"}, _d0)

for _r in range(1, BOUND):
    _d = decide(_r)
    check("A2.%d round %d still continues" % (_r, _r),
          _d.get("continue") is True
          and _d.get("reason") == "goal_unverified_retry", _d)

_dlast = decide(BOUND)
check("A3 the round AFTER the bound stops as goal_unverified",
      _dlast == {"continue": False, "reason": "goal_unverified"}, _dlast)
check("A3b it never claims the goal was reached",
      _dlast.get("reason") != "goal_reached", _dlast)

# A different bound really moves the stop (the number is not baked in).
check("A4 bound=1 continues at round 0 and stops at round 1",
      decide(0, bound=1).get("continue") is True
      and decide(1, bound=1).get("reason") == "goal_unverified")

# ---- B. opt-out keeps the shipped hard stop ---------------------------------
_off = decide(0, bound=0)
check("B1 goal_unverified_rounds=0 keeps the immediate stop",
      _off == {"continue": False, "reason": "goal_unverified"}, _off)
_off_none = keepgoing.decide(0, 0, 0, NOW, goal_mode=True, goal_complete=True,
                             goal_verified=False)
check("B2 omitting the argument uses the opt-out default (no silent behaviour change)",
      _off_none == {"continue": False, "reason": "goal_unverified"}, _off_none)

# ---- C. a verified goal still closes ---------------------------------------
_v = decide(0, verified=True)
check("C1 a VERIFIED complete goal stops as goal_reached",
      _v == {"continue": False, "reason": "goal_reached"}, _v)

# ---- D. an incomplete plan is unaffected -----------------------------------
_inc = decide(0, complete=False)
check("D1 an incomplete goal plan keeps working", _inc.get("continue") is True, _inc)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
