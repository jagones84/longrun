#!/usr/bin/env python3
"""9e4c7a1f6b25 — a COMPLETED goal does not re-arm the end-of-turn verifier

WHY (operator report 2026-12-12, measured on session `architect`):

    ⚠ goal not verified · turn took 8m 12s · 29 rounds · 26 steps · 7.09M tok
    "but there was no goal active maybe? you got stuck in verification of end
     turn never stopping it"

The goal record was `completed` with `verified=True`, so `goal_mode` was False and
`_verifier_ok` turned ON:

    _verifier_ok = bool(_total_work_steps and not autonomous and not plan_only
                        and not goal_mode and _request_thread_text)

`turn_verify` then judged every closing answer; each "incomplete" verdict granted
another work round AND re-armed `_midwork_left`, so the ceiling became
max_rounds × (1 + CHAT_MIDWORK_REARMS) = 6 × 4 = 24 rounds of judge calls. The
operator paid 7.09M tokens for a goal that was ALREADY verified.

A completed, independently verified goal is DONE. There is nothing left for the
end-of-turn completeness verifier to judge, and re-entering it re-opens work the
goal judge already closed.

Run: python3 tests/acceptance/9e4c7a1f6b25_completed_goal_skips_turn_verify.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, 'src'))

PASS, FAIL = [], []


def check(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print(("%-5s " % ("PASS" if ok else "FAIL")) + name
          + (("  [" + str(detail)[:170] + "]") if detail else ""))


import inspect  # noqa: E402

from longrun.agent import agent as A  # noqa: E402
from longrun.plan import goal as G  # noqa: E402

# ------------------------------------------------------------------ the clause
# The gate lives in `chat_once`. Find the `_verifier_ok = bool(...)` assignment
# and assert it consults the goal record, not merely `goal_mode`.
src = inspect.getsource(A.chat_once)
# The gate spans several lines; take the paragraph around the assignment.
_idx = src.find('_verifier_ok = bool(')
check('A1 the verifier gate is present and findable', _idx >= 0)
gate = src[_idx:_idx + 400] if _idx >= 0 else ""

check('A2 the gate still excludes explicit goal mode', 'goal_mode' in gate, gate[:200])
check('A3 the gate consults whether the goal is ALREADY completed',
      '_goal_already_closed' in gate,
      gate[:200])

# The helper the gate should call, if the fix introduces one.
check('A4 a helper decides "this goal is already closed"',
      hasattr(A, '_goal_already_closed') or '_goal_already_closed' in src,
      'expected a named predicate rather than an inline blob')

# ---------------------------------------------------- the predicate behaviour
if hasattr(A, '_goal_already_closed'):
    SID = 'acc-9e4c7a1f6b25'
    REC = G.path(SID)
    if os.path.exists(REC):
        os.remove(REC)

    from longrun.plan import taskgraph as TG
    TG.reset(SID)

    check('B1 no goal record -> not "already closed"',
          A._goal_already_closed({'id': SID}) is False)

    G.start(SID, 'a goal that will be completed')
    g = TG.load(SID) or TG.ensure(SID)
    TG.add_node(g, 'do the thing')
    TG.save(g)

    rec = G.load(SID)
    check('B2 an ACTIVE goal is not "already closed"', rec.get('status') == 'active')
    check('B3 the predicate says False for an ACTIVE goal',
          A._goal_already_closed({'id': SID}) is False)

    G.pause(SID, 'operator paused')
    check('B4 a PAUSED goal is not "already closed" (the operator may resume)',
          A._goal_already_closed({'id': SID}) is False)

    G.resume(SID)
    g = TG.load(SID)
    for _n in TG.plan_nodes(g):
        if _n.get('status') != 'done':
            TG.complete_node(g, _n.get('id'), evidence='did it',
                             sources=[os.path.join(REPO, 'AGENTS.md')])
    TG.save(g)
    G.complete(SID, 'verified: plan complete + independent check passed')
    rec = G.load(SID)
    check('B5 the goal is COMPLETED', rec.get('status') == 'completed', rec.get('status'))
    check('B6 the predicate says True for a COMPLETED goal',
          A._goal_already_closed({'id': SID}) is True)
    check('B7 it is False again once the plan REOPENS the goal',
          (lambda: (TG.add_node(TG.load(SID) or TG.ensure(SID), 'new work'),
                    TG.save(TG.load(SID)),
                    A._goal_already_closed({'id': SID}))[-1])() is False,
          'a reopened plan is work again, never "already closed"')

    if os.path.exists(REC):
        os.remove(REC)
    TG.reset(SID)

# ------------------------------------------------- the ceiling is not the point
check('C1 the verifier budget is still bounded',
      int(A.CHAT_MIDWORK_REARMS or 0) >= 0 and int(A.CHAT_CLOSE_ACTIONS or 0) > 0,
      {'close': A.CHAT_CLOSE_ACTIONS, 'rearms': A.CHAT_MIDWORK_REARMS})

print()
print('%d/%d PASS' % (len(PASS), len(PASS) + len(FAIL)))
sys.exit(0 if not FAIL else 1)
