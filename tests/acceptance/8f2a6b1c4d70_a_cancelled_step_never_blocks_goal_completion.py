#!/usr/bin/env python3
"""8f2a6b1c4d70 — a cancelled step never blocks goal completion

WHY (operator report 2026-12-12, session `architect`, measured live):

    progress() : {"steps": 8, "open": 0, "done": 8, "struck": 3,
                  "unproven": 0, "total": 11, "complete": false}
    verify()   : "the plan is not complete: it has no evidence-backed done step"

`progress()` excludes cancelled/superseded nodes from the denominator, so it
reported 8/8 done -- but `goal_complete()` (taskgraph.py) only accepted a
`superseded` node carrying a `reason`. A `cancelled` node has no such branch, and
`cancel_node()` writes no reason, so ONE cancelled step made the goal permanently
unverifiable: the bar could never go green again, and the operator was told "no
evidence-backed done step" while 8 steps carried evidence.

The two functions must agree on what work the goal is still accountable for.

Run: python3 tests/acceptance/8f2a6b1c4d70_a_cancelled_step_never_blocks_goal_completion.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, 'src'))

PASS, FAIL = [], []


def check(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print(("%-5s " % ("PASS" if ok else "FAIL")) + name
          + (("  [" + str(detail)[:170] + "]") if detail else ""))


from longrun.plan import goal as G  # noqa: E402
from longrun.plan import taskgraph as TG  # noqa: E402

SID = 'acc-8f2a6b1c4d70'
REC = G.path(SID)


def fresh(objective='exercise cancelled nodes'):
    if os.path.exists(REC):
        os.remove(REC)
    TG.reset(SID)
    G.start(SID, objective)
    g = TG.load(SID) or TG.ensure(SID)
    return g


# ---------------------------------------------------------------- the defect
g = fresh()
TG.add_node(g, 'a step that will be cancelled')
TG.save(g)
g = TG.load(SID)
nid = TG.plan_nodes(g)[0].get('id')
TG.cancel_node(g, nid)
TG.save(g)

prog = G.progress(SID)
check('C1 progress() does not count a cancelled step as open', prog.get('open') == 0, prog)
check('C2 progress() reports no actionable work left', prog.get('steps') == 0, prog)

# A cancelled node with NO done node is still not proof: goal_complete must stay False.
check('C3 a plan of ONLY cancelled steps is not completion',
      TG.goal_complete(TG.load(SID)) is False)

# ------------------------------------------------- with real, proven work done
g = fresh()
TG.add_node(g, 'produce the artefact')
TG.add_node(g, 'a step that will be cancelled')
TG.save(g)
g = TG.load(SID)
nodes = TG.plan_nodes(g)
done_id = nodes[0].get('id')
cancel_id = nodes[1].get('id')

ART = os.path.join(REPO, 'src', 'longrun', 'plan', 'taskgraph.py')
check('C4 the cited artefact exists (fixture sanity)', os.path.exists(ART), ART)

TG.complete_node(g, done_id, evidence='produced it and checked it on disk',
                 sources=[ART])
TG.cancel_node(g, cancel_id)
TG.save(g)

g2 = TG.load(SID)
prog2 = G.progress(SID)
check('C5 progress(): the cancelled step is struck, not open',
      prog2.get('open') == 0 and prog2.get('done') == 1 and prog2.get('struck') == 1,
      prog2)
check('C6 goal_complete IGNORES a cancelled step (the fix)', 
      TG.goal_complete(g2) is True,
      'a cancelled step must not make the goal permanently unverifiable')

# A DONE node still needs evidence: that rule is untouched.
g3 = fresh()
TG.add_node(g3, 'a claim with no proof')
TG.save(g3)
g3 = TG.load(SID)
TG.complete_node(g3, TG.plan_nodes(g3)[0].get('id'), evidence='I did it')
TG.save(g3)
# A DONE step whose only evidence is a CLAIM is accepted by `goal_complete` today
# (measured: has_evidence True for a claim-only entry) — `claim_only_nodes` DETECTS it
# and that distinction is pinned in C7b. The blocking case is a done step with NO
# evidence entry at all: build one by clearing the evidence list.
g7 = fresh()
TG.add_node(g7, 'a step with no evidence at all')
TG.save(g7)
g7 = TG.load(SID)
n7 = TG.plan_nodes(g7)[0].get('id')
TG.complete_node(g7, n7, evidence='I did it')
TG.save(g7)
g7 = TG.load(SID)
for n in TG.plan_nodes(g7):
    if n.get('id') == n7:
        n['evidence'] = []
TG.save(g7)
check('C7 a done step with NO evidence entry still blocks completion',
      TG.goal_complete(TG.load(SID)) is False)
# A DONE step whose only evidence is a CLAIM is reported by `claim_only_nodes`;
# `goal_complete` accepts it today (a separate, open question) — pinned so the
# distinction is visible rather than silently assumed.
g7 = fresh()
TG.add_node(g7, 'a claim with no proof')
TG.save(g7)
g7 = TG.load(SID)
TG.complete_node(g7, TG.plan_nodes(g7)[0].get('id'), evidence='I did it')
TG.save(g7)
check('C7b claim-only evidence is DETECTED by claim_only_nodes',
      len(TG.claim_only_nodes(TG.load(SID))) == 1,
      TG.claim_only_nodes(TG.load(SID)))

# An OPEN step still blocks completion.
g4 = fresh()
TG.add_node(g4, 'proven work')
TG.add_node(g4, 'still open')
TG.save(g4)
g4 = TG.load(SID)
nodes4 = TG.plan_nodes(g4)
TG.complete_node(g4, nodes4[0].get('id'), evidence='did it', sources=[ART])
TG.save(g4)
check('C8 an OPEN step still blocks completion',
      TG.goal_complete(TG.load(SID)) is False)

# A superseded node is IGNORED like a cancelled one now: the denominator rule of
# `progress()` and `goal_complete()` agree, and a superseded step with a reason
# never blocked anything.
g5 = fresh()
TG.add_node(g5, 'proven work')
TG.add_node(g5, 'replaced by a new plan')
TG.save(g5)
g5 = TG.load(SID)
nodes5 = TG.plan_nodes(g5)
TG.complete_node(g5, nodes5[0].get('id'), evidence='did it', sources=[ART])
TG.update_node(g5, nodes5[1].get('id'), status='superseded', reason='replaced by a new plan')
TG.save(g5)
check('C9 a superseded step with a reason does not block either',
      TG.goal_complete(TG.load(SID)) is True)

# ------------------------------------------------- end to end through verify()
g = fresh('produce notes/GOAL-WORKFLOW-VERIFICATION.md and drop a step')
TG.add_node(g, 'produce the document')
TG.add_node(g, 'a step that will be cancelled')
TG.save(g)
g = TG.load(SID)
nodes = TG.plan_nodes(g)
TG.complete_node(g, nodes[0].get('id'),
                 evidence='the document exists at notes/GOAL-WORKFLOW-VERIFICATION.md',
                 sources=[ART])
TG.cancel_node(g, nodes[1].get('id'))
TG.save(g)

v = G.verify(SID, judge=False)
# The plan is complete and the artefact layer passes; with the judge DISABLED the
# verdict cannot be positive (no independent pass), but the MISSING list must name
# the real gap, not a configuration that was never involved.
_ms = v.get('missing') or []
check('C10 a cancelled-only remainder is NOT reported as a missing plan step',
      not any('steps still open' in m or 'no evidence-backed done step' in m
              for m in _ms), _ms)
check('C11 the artefact layer accepts the cancelled-only plan',
      any(isinstance(c, dict) and c.get('layer') == 'artefacts' and c.get('ok') is True
          for c in v.get('checks') or []), v.get('checks'))

# cleanup
if os.path.exists(REC):
    os.remove(REC)
TG.reset(SID)

print()
print('%d/%d PASS' % (len(PASS), len(PASS) + len(FAIL)))
sys.exit(0 if not FAIL else 1)
