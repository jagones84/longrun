#!/usr/bin/env python3
"""db5d441cb2b5 — a complete goal plan that is not INDEPENDENTLY VERIFIED keeps working

WHY (re-pinned 2026-12-13, operator): "after a goal if not achieved the LLM shall
continue if achieved shall stop … simply find the cause not making it continue when
not achieved and never go out of run (doing nothing) when the goal is achieved
(verified)".

`keepgoing.decide` returned `goal_reached` as soon as the TASK LIST looked complete,
with no regard for the durable goal's INDEPENDENT verdict (operator, live screenshot
2026-12-12). The 2026-12-12 fix stopped it as `goal_unverified` after a 4-round
retry and then had `goal.continue_after_verification` PAUSE the goal and ASK the
human — so a goal that was simply not yet achieved stopped instead of continuing,
and the session sat with an ACTIVE goal and nothing running. The operator has now
made the rule explicit: the task list is the agent's CLAIM, the INDEPENDENT check is
the authority — NOT verified ⇒ KEEP WORKING (bounded by the goal round budget, the
no-progress bound and the wall clock), VERIFIED ⇒ STOP.

Covers:
  A keepgoing.decide — in goal mode a complete plan whose goal is NOT verified keeps
    working (`goal_unverified_retry`), and stops as `goal_reached` ONLY when the goal
    IS verified (no regression); an incomplete goal plan still keeps working
  B goal.continue_after_verification — a COMPLETE plan whose goal the independent
    check did not verify CONTINUES (a fresh auto-round reservation) instead of
    pausing and asking; the human ASK stays for the one case it was meant for, NO
    verifier configured at all (the `no_verifier` arm)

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
# The per-TURN decision the agent loop makes (it passes goal_unverified_rounds=None
# so the config bound applies): a complete-but-unverified goal gets another round.
_agent = keepgoing.decide(0, 0, 0, _now, goal_mode=True,
                          goal_complete=True, goal_verified=False,
                          goal_unverified_rounds=None)
check("A1 a complete plan whose goal is NOT verified keeps working this turn",
      _agent.get("continue") is True
      and _agent.get("reason") == "goal_unverified_retry", _agent)
check("A1b it is never reported as goal_reached",
      _agent.get("reason") != "goal_reached", _agent)

# The per-turn bound still exists (opt-out default = 0): the TURN ends as
# goal_unverified, but the goal is not abandoned — the cross-turn supervisor
# CONTINUES it (part B below).
_unverified = keepgoing.decide(0, 0, 0, _now, goal_mode=True,
                               goal_complete=True, goal_verified=False)
check("A1c the per-turn opt-out still ends the TURN as goal_unverified (never reached)",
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


# ---- B. goal.continue_after_verification: CONTINUE, do not pause/ask ----------
SID = "goal-unverified-stop"
G.start(SID, "make the requested artifact")
_graph = TG.ensure(SID, session_id=SID, goal="make the requested artifact")
TG.add_node(_graph, "Create the artifact", status="done",
            evidence="cmd=make output=ok exit=0")
TG.save(_graph)
check("B1 the plan (every step done WITH evidence) reads complete",
      G.progress(SID)["complete"] is True, G.progress(SID))

# The INDEPENDENT check ran and FAILED on a real gap: an acceptance layer exists,
# so this is actionable MISSING WORK — the goal must keep working, never ask.
_rec = G.load(SID)
_rec["verification"] = {
    "verified": False,
    "checks": [{"layer": "acceptance", "ok": False}],
    "missing": ["the acceptance check failed (exit 1): bash tests/check.sh"],
    "at": round(time.time(), 3),
}
G.save(_rec)

_decision = G.continue_after_verification(SID)
check("B2 a complete-but-unverified goal CONTINUES (the gaps are work)",
      _decision.get("continue") is True, _decision)
check("B3 it does NOT ask the human and NEVER claims goal_reached",
      not _decision.get("ask") and _decision.get("reason") != "goal_reached", _decision)
check("B4 the goal stays ACTIVE with the verifier's gaps carried forward",
      (G.load(SID) or {}).get("status") == "active"
      and bool(_decision.get("missing")), (G.load(SID), _decision))

# The ONE case that still asks: NO goal-level verifier configured at all.
_rec = G.load(SID)
_rec["verification"] = {"verified": False, "checks": [],
                        "missing": ["no independent goal verification passed"],
                        "at": round(time.time(), 3)}
_rec["status"] = "active"
G.save(_rec)
_decision = G.continue_after_verification(SID)
check("B5 with NO verifier configured the operator is ASKED, not rescheduled",
      _decision.get("continue") is False
      and _decision.get("reason") == "no_verifier", _decision)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
