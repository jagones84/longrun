#!/usr/bin/env python3
"""A goal that reached `completed` with a POSITIVE verdict must keep it.

Operator report 2026-12-12 (screenshot of the Active-goal bar): a verified goal
"disappeared" and no 'goal verified' message appeared. The bar showed
`PINNED / Architect 16%` with no verdict at all.

Cause, measured with `.longrun/scratch/prove_empty_plan_hole.py`:

  BEFORE (plan: 1 done node)  stored=completed  effective=completed  verified=True
  AFTER  (plan emptied)       goal_complete({}) = False
                              effective_status = `reopened`
                              verified = False
                              missing = ['the plan reopened: 0/0 steps open']

Three separate places conspire:

  1. `taskgraph.goal_complete()` returns False when `plan_nodes()` is empty
     (`if not nodes: return False`) — an empty plan is not proof of completion,
     which is right for a goal that never worked, but WRONG once a verified goal
     already completed: the plan being replaced is the ordinary case of `todo.write`
     starting a new list.
  2. `goal._effective_status()` maps `completed` + `not complete` to `reopened`.
  3. `goal.status()` degrades a stored `verified: True` to False whenever the plan
     is not complete, and appends "the plan reopened".

So the moment the agent replaces its todo list after a verified completion, the
operator's bar loses the goal AND loses the verdict.

The contract pinned here: a `completed` goal carries its verdict. Only an
INVALIDATING event (the operator resuming/reopening the work, or a fresh
verification that fails) may take it back.
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, 'src'))

PASS, FAIL = [], []


def check(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print("%-5s %s%s" % ("PASS" if ok else "FAIL", name,
                         ("  [" + str(detail)[:170] + "]") if detail else ""))


from longrun.plan import goal as G          # noqa: E402
from longrun.plan import taskgraph as TG    # noqa: E402

SID = 'acc-9d2f6b1c4e87'
REC = G.path(SID)


def fresh_verified_goal():
    """A goal that really completed with a positive independent verdict."""
    if os.path.exists(REC):
        os.remove(REC)
    TG.reset(SID)
    G.start(SID, 'a goal that completed and was verified')
    g = TG.load(SID) or TG.ensure(SID)
    TG.add_node(g, 'the one step')
    TG.save(g)
    g = TG.load(SID)
    for nid in [n.get('id') for n in TG.plan_nodes(g) if n.get('status') != 'done']:
        TG.complete_node(g, nid, evidence='done and observed',
                         sources=['src/longrun/plan/goal.py'])
    TG.save(g)
    rec = G.load(SID)
    rec['verification'] = {'verified': True, 'missing': [],
                           'checks': [{'layer': 'artefacts', 'ok': True},
                                      {'layer': 'judge', 'ok': True}],
                           'at': rec.get('updated') or 0}
    G.save(rec)
    return G.complete(SID, 'verified: plan complete + independent check passed')


# ---------------------------------------------------------------------------
# A: the baseline — a completed+verified goal reads as completed
# ---------------------------------------------------------------------------

rec = fresh_verified_goal()
check('A0 the fixture goal is completed', (rec or {}).get('status') == 'completed',
      (rec or {}).get('status'))

st = G.status(SID)
check('A1 its effective status is completed (no plan change yet)',
      st.get('effective_status') == 'completed', st.get('effective_status'))
check('A2 its verdict is verified',
      (st.get('verification') or {}).get('verified') is True,
      (st.get('verification') or {}).get('verified'))

# ---------------------------------------------------------------------------
# B: THE DEFECT — emptying the plan must not erase a completed verdict
# ---------------------------------------------------------------------------

fresh_verified_goal()
TG.reset(SID)          # the ordinary outcome of `todo.write` starting a new list

st2 = G.status(SID)
check('B1 a completed goal with an EMPTY plan is still completed',
      st2.get('effective_status') == 'completed',
      st2.get('effective_status'))
check('B2 the operator still sees verified=true',
      (st2.get('verification') or {}).get('verified') is True,
      (st2.get('verification') or {}).get('verified'))
check('B3 the empty plan is NOT reported as a reopening',
      not any('reopened' in str(m) for m in
              (st2.get('verification') or {}).get('missing') or []),
      (st2.get('verification') or {}).get('missing'))

# `goal_complete` itself keeps its strict meaning for work that never completed:
# an empty plan is still not proof for a goal that is STARTING.
check('B4 an empty plan is still not proof for a goal that never completed',
      TG.goal_complete({}) is False and TG.goal_complete(None) is False)

# ---------------------------------------------------------------------------
# C: a goal that never completed must still be refused by an empty plan
# ---------------------------------------------------------------------------

SID_OPEN = 'acc-9d2f6b1c4e87-open'
REC_OPEN = G.path(SID_OPEN)
if os.path.exists(REC_OPEN):
    os.remove(REC_OPEN)
TG.reset(SID_OPEN)
G.start(SID_OPEN, 'a goal with no work done yet')
st3 = G.status(SID_OPEN)
check('C1 an ACTIVE goal with an empty plan is not completed',
      st3.get('effective_status') == 'active', st3.get('effective_status'))
check('C2 it is not presented as verified',
      (st3.get('verification') or {}).get('verified') is not True,
      (st3.get('verification') or {}).get('verified'))

# ---------------------------------------------------------------------------
# D: an operator RESUME is the real invalidation, and it still works
# ---------------------------------------------------------------------------

fresh_verified_goal()
# The operator's real invalidation: the plan is no longer complete (here: emptied)
# and the operator puts the goal back to work. Resuming a completed goal whose plan
# is STILL complete must stay a no-op — the work is genuinely done.
noop = G.resume(SID)
check('D0 resuming a completed goal with a COMPLETE plan is a no-op',
      noop is None, noop)
TG.reset(SID)
res = G.resume(SID)
check('D1 an explicit resume reopens a completed goal', (res or {}).get('status') == 'active',
      (res or {}).get('status'))
st4 = G.status(SID)
check('D2 the bar no longer claims completion after a real resume',
      st4.get('effective_status') != 'completed', st4.get('effective_status'))

# ---------------------------------------------------------------------------
# E: a VERIFIED completion is FINAL — open work does not reopen it (2026-12-13)
# ---------------------------------------------------------------------------
# Operator: "if achieved (verified) shall stop … never go out of run (doing
# nothing) when the goal is achieved". The independent check is the authority, so
# an open todo the agent left behind (or opened after the check) must NOT reopen a
# goal the check PASSED — that kept the session in GOAL MODE for ever with the bar
# reading "active". Only an UNVERIFIED completion can reopen (part D + B above).

fresh_verified_goal()
g = TG.load(SID) or TG.ensure(SID)
TG.add_node(g, 'new work after the completion')
TG.save(g)
st5 = G.status(SID)
check('E1 a VERIFIED completion is NOT reopened by open work',
      st5.get('effective_status') == 'completed', st5.get('effective_status'))
check('E2 the operator still sees the verified verdict',
      (st5.get('verification') or {}).get('verified') is True,
      (st5.get('verification') or {}).get('verified'))

# ... but an UNVERIFIED completion with open work DOES reopen (no over-correction).
fresh_verified_goal()
_rec5 = G.load(SID)
_rec5['verification'] = dict(_rec5.get('verification') or {}, verified=False)
G.save(_rec5)
g = TG.load(SID) or TG.ensure(SID)
TG.add_node(g, 'new work after an unverified completion')
TG.save(g)
check('E3 an UNVERIFIED completion with open work still reopens (no over-correction)',
      G.status(SID).get('effective_status') == 'reopened',
      G.status(SID).get('effective_status'))

# cleanup
for p in (REC, REC_OPEN):
    if os.path.exists(p):
        os.remove(p)
TG.reset(SID)
TG.reset(SID_OPEN)

print()
print('%d/%d PASS' % (len(PASS), len(PASS) + len(FAIL)))
sys.exit(0 if not FAIL else 1)
