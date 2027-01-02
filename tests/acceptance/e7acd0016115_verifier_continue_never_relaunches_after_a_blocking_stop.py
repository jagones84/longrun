#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the closure verifier never relaunches a turn that ended in) — pins wording/structure/call-shape in agent, src/longrun/agent; drift reddens it with the behaviour intact
"""e7acd0016115 — the closure verifier never relaunches a turn that ended in
a BLOCKING stop (autodebug 20261220-1405).

Measured live 2026-12-20 (session muse-e2e-repeat-cap2, turn c50c6e45): the
new `same_call_repeat` cap stopped the turn exactly as designed — then the
independent closure verifier judged the request incomplete and CONTINUE'd
it, THREE times. Each relaunch is a fresh invocation with fresh counters,
so the cap re-armed and re-tripped from zero and all 12 requested identical
calls eventually executed. The keepgoing supervisor already honours the
blocking-stop contract (`memory/lifecycle._BLOCKED_STOPS`); the plain-chat
end-game did not consult the stop reason at either of its two relaunch
doors (the post-turn verifier bounce, and the forced close whose verdict
re-arms work rounds).

This pin locks:
  A  `lifecycle.is_blocked_stop` classifies the anti-loop / delegation
     stops as blocked, and ordinary stops (incomplete, budget, user, goal)
     as not blocked — the ONE predicate both supervisors consult;
  B  `agent._blocked_stop` mirrors that predicate and never raises;
  C  the verifier bounce call site is guarded by it;
  D  the forced-close condition excludes a LIFECYCLE blocking stop (the
     closure door, opened for `no_progress` on 2026-12-27 so a fact-free
     stop still gets its closing round — see pin `5218d995e948`);
  E  the bounce still exists for non-blocked turns (the verifier is not
     disabled, only outranked).

Deterministic: no model, no network, no server.
Run: python3 tests/acceptance/e7acd0016115_verifier_continue_never_relaunches_after_a_blocking_stop.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


from longrun.memory import lifecycle as LC  # noqa: E402

for _r in ("same_call_repeat", "blocked_repeat", "blocked", "delegation_failed"):
    check("A blocked: %s" % _r, LC.is_blocked_stop(_r))
for _r in ("incomplete", "open_todos", "budget", "user_stop", "goal_reached",
           "model_error", None, ""):
    check("A not blocked: %r" % _r, not LC.is_blocked_stop(_r))

from longrun.agent import agent as AG  # noqa: E402

check("B agent._blocked_stop mirrors the predicate",
      AG._blocked_stop("same_call_repeat") is True
      and AG._blocked_stop("incomplete") is False
      and AG._blocked_stop(None) is False)

SRC = _read("src", "longrun", "agent", "agent.py")
check("C the verifier bounce is guarded by the blocking-stop predicate",
      "_tv_bounce = None\n        if not _blocked_stop(_kg_stop_reason, sess=sess, goal_mode=goal_mode):" in SRC
      and "_tv_bounce = _turn_verify_bounce(answer, _request_thread_text, sess,"
      in SRC)
check("D the forced close excludes a LIFECYCLE blocking stop",
      "and not _blocked_stop(_kg_stop_reason, closure=True)):" in SRC)
check("E the bounce machinery still exists (verifier not disabled)",
      "def _turn_verify_bounce(" in SRC and "_turn_verify_text(" in SRC)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
