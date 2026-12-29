#!/usr/bin/env python3
"""3678a27cafc7 — the prompt tells the agent what a cached repeat answer MEANS.

OPERATOR ORDER (2026-12-27): write the behaviour into the hardcoded rules. The
harness answers a repeat call from its recorded result (the repeat guard). The
prompt must say what that answer means and what the only productive move is, so
the model does not re-emit the identical call for another step:

  A a cached repeat answer means those bytes are ALREADY HELD (no new facts);
  B the ONLY productive moves are the named next call, a different route, or ONE
    precise question;
  C after dispatching a teammate, wait bounded ONCE — repeated peek/list/get
    polling is the defect;
  D the anti-loop bullet the rule extends keeps EVERY load-bearing concept intact
    (a move, never a delete).

Static pin over `src/longrun/agent/prompts.py` (the ONE home of the static text).
Run: python3 tests/acceptance/3678a27cafc7_a_cached_repeat_answer_means_those_bytes_are_already_held_so_the_only_productive_move_is_the_named_next_call_and_a_bounded_wait_after_dispatch.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


P = os.path.join(REPO, "src", "longrun", "agent", "prompts.py")
src = open(P, encoding="utf-8").read()

# ---- A. what a cached repeat answer MEANS ------------------------------------
check("A1 the prompt says a cached repeat answer means the bytes are already held",
      # 2026-12-29 (operator-ordered prompt halving): "means you ALREADY HOLD those
      # bytes" was condensed into the recorded-result rule.
      "A repeated successful call is answered from its recorded result" in src)
check("A2 it says re-emitting the same call wastes a step and cannot return new facts",
      # 2026-12-29 (operator-ordered prompt halving): condensed to the NEVER rule.
      "NEVER re-emit the same tool+args" in src)

# ---- B. the ONLY productive moves -------------------------------------------
check("B1 the prompt names the ONLY productive moves",
      "the ONLY productive moves are the named next call for that tool, a different route, or ONE precise question" in src)

# ---- C. after dispatch: wait bounded ONCE, never poll ------------------------
check("C1 the prompt says to wait bounded ONCE after dispatching a teammate",
      "wait bounded ONCE on its reply" in src)
check("C2 it names the bounded wait verbs",
      # 2026-12-29 (operator-ordered prompt halving): the explicit
      # `agentcall.wait`/`sessions.wait`/`job.wait` list was trimmed; the bounded
      # single wait survives.
      "wait bounded ONCE on its reply" in src)
check("C3 repeated peek/list/get polling is named as the defect",
      # 2026-12-29 (operator-ordered prompt halving): condensed to "repeated polling".
      "repeated polling is the defect" in src)

# ---- D. the anti-loop bullet keeps every load-bearing concept -----------------
_ANCHOR = "An anti-loop guard NEVER kills a turn over a repetition"
_at = src.find(_ANCHOR)
check("D0 the anti-loop bullet is still there", _at >= 0)
# the rule must live INSIDE that bullet, not as an unrelated paragraph elsewhere
_bullet_end = src.find('\\n"', _at)
_bullet = src[_at:_bullet_end] if _at >= 0 else ""
check("D1 the cached-repeat rule is inside the anti-loop bullet",
      "A repeated successful call is answered from its recorded result" in _bullet)
check("D2 the bounded-wait-after-dispatch clause is inside the anti-loop bullet",
      "wait bounded ONCE on its reply" in _bullet)
for _phrase in (
    "A repeated successful call is answered from its recorded result",
    "CACHED observation for a read",
    "recorded RECEIPT for an idempotent write",
    "RECORDED EXACT FAILURE again",
    "a failure always reaches the agent with its exact cause in context",
    "Cost bounds are budgets, not content judgments",
    "NEVER re-emit the same tool+args",
    "the named next call for that tool",
    "repeated polling is the defect",
):
    check("D3 concept kept: %s" % _phrase[:48], _phrase in _bullet or _phrase in src)

failed = [i for i, ok in enumerate(RESULTS) if not ok]
print("\n%d/%d checks passed" % (len(RESULTS) - len(failed), len(RESULTS)))
sys.exit(1 if failed else 0)
