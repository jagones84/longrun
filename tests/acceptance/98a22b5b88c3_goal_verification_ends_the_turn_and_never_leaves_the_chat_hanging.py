#!/usr/bin/env python3
"""98a22b5b88c3 — a VERIFIED goal ENDS the turn (it never leaves the chat hanging)

WHY: the operator reported "the chat webui doesn't go on after goal verification"
(2026-12-12). `keepgoing.decide` is the ONE place that decides whether a goal turn
runs another round or closes, and the close is what publishes the terminal frame:
if the arm returns `continue: True` for a VERIFIED goal, the loop keeps calling the
model on a goal that is already settled and the chat never shows DONE; if it
returns anything but the typed reason `goal_reached`, the footer cannot print
success. This pin asserts the four arms that matter, with `goal_verified` as the
ONLY discriminator between them — so a regression in either direction
(hang-after-verify, or stop-on-unverified) turns this red.

Run: python3 tests/acceptance/98a22b5b88c3_goal_verification_ends_the_turn_and_never_leaves_the_chat_hanging.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + (("  :: " + str(detail)) if detail and not ok else ""))


try:
    from longrun.plan import keepgoing

    # A turn that has already spent a few rounds: `started` is in the past and
    # `now` is its twin, so the wall-clock budget can never be the reason.
    STARTED = 1000.0
    NOW = 1001.0

    def decide(**kw):
        base = dict(open_nodes=0, rounds=3, stale=0, started=STARTED, now=NOW,
                    goal_mode=True, goal_complete=True, goal_verified=True,
                    goal_unverified_rounds=4)
        base.update(kw)
        return keepgoing.decide(**base)

    # ---- A. the operator's defect: a VERIFIED goal must END the turn ---------
    out = decide(goal_verified=True)
    check("A1 a verified goal does NOT continue", out.get("continue") is False, out)
    check("A2 a verified goal closes with the typed reason 'goal_reached'",
          out.get("reason") == "goal_reached", out)

    # ... and it ends the turn at ONCE, not after burning the retry budget.
    out = decide(goal_verified=True, rounds=0)
    check("A3 the close does not depend on the round counter",
          out.get("reason") == "goal_reached", out)

    # ---- B. the opposite direction: UNVERIFIED keeps working, then stops ----
    out = decide(goal_verified=False, rounds=0)
    check("B1 an unverified complete goal keeps working (retry)",
          out.get("continue") is True and out.get("reason") == "goal_unverified_retry", out)

    out = decide(goal_verified=False, rounds=4)
    check("B2 past the bound it stops typed as 'goal_unverified'",
          out.get("continue") is False and out.get("reason") == "goal_unverified", out)

    check("B3 unverified is NEVER reported as goal_reached",
          decide(goal_verified=False, rounds=99).get("reason") != "goal_reached")

    # ---- C. an INCOMPLETE plan is unaffected: it keeps going ----------------
    out = decide(open_nodes=3, goal_complete=False, goal_verified=None)
    check("C1 an incomplete goal plan continues instead of closing",
          out.get("continue") is True and out.get("reason") is None, out)

    # a goal turn that stops producing progress spends its recovery rounds, then
    # ends as no_progress — the INCOMPLETE-plan bound, distinct from the verified close.
    _np = int(keepgoing.cfg(None)["no_progress_rounds"])
    out = decide(open_nodes=3, goal_complete=False, goal_verified=None, stale=_np)
    check("C2 a stale incomplete goal spends a recovery round",
          out.get("continue") is True and out.get("reason") == "goal_recovery", out)
    # 2026-12-29: a bounded `no_progress_recoveries` budget is spent BEFORE the
    # honest no_progress stop (operator: no-progress must not block agents while
    # work remains). Assert the stop with the budget spent.
    out = decide(open_nodes=3, goal_complete=False, goal_verified=None, stale=_np * 2,
                 no_progress_recoveries_used=int(keepgoing.cfg(None).get("no_progress_recoveries", 0)))
    check("C3 a fully stale incomplete goal ends as no_progress",
          out.get("continue") is False and out.get("reason") == "no_progress", out)

    # ---- D. the gate is INERT outside goal mode -----------------------------
    out = decide(goal_mode=False, goal_complete=None, goal_verified=None)
    check("D1 non-goal mode with a closed plan still closes on goal_reached",
          out.get("continue") is False and out.get("reason") == "goal_reached", out)

    # ---- E. a human STOP outranks everything, verified or not ---------------
    out = decide(aborted=True, goal_verified=True)
    check("E1 an explicit stop wins over a verified goal",
          out.get("continue") is False and out.get("reason") == "user_stop", out)

    # ---- F. ONE home for the bound ------------------------------------------
    out = keepgoing.decide(open_nodes=0, rounds=0, stale=0, started=STARTED, now=NOW,
                           goal_mode=True, goal_complete=True, goal_verified=False,
                           goal_unverified_rounds=None)
    check("F1 goal_unverified_rounds=None resolves from config, not a literal",
          out.get("reason") == "goal_unverified_retry", out)

finally:
    pass

print("\n%d PASS / %d FAIL" % (len(RESULTS) - RESULTS.count(False), RESULTS.count(False)))
sys.exit(0 if all(RESULTS) else 1)
