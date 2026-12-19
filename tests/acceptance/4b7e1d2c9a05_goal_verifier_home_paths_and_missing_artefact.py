#!/usr/bin/env python3
"""Two goal-verifier defects the operator hit on 2026-12-12 (session `architect`).

A. A citation that starts with `~` is a REAL path but was joined to the workspace,
   so a file that exists was reported "not found". Measured live: the harness's own
   verdict said `n102 cites ~/.longrun/data/goals/5cfa56223e21.json (not found)`
   while that file existed, and `_path_candidate` returned the string unchanged
   with `os.path.isabs() == False`.

B. Because the artefact layer reported a gap, `verify()` SKIPPED the judge
   (`goal.py: "if cfg.get(judge) and plan complete and not art_missing"`), so the
   checks carried no `judge` layer. `continue_after_verification` then took the
   `no_verifier` branch and paused the goal with
   "no goal-level verifier is configured; enable the goal judge ..." — a FALSE
   statement (`config/tools.yaml` has `goal_verify.judge: true`) that sends the
   operator to change a configuration already correct. A missing artefact is
   MISSING WORK. (2026-12-13, operator "if not achieved the LLM shall continue"):
   missing work is not a question for the human — the goal CONTINUES and reserves
   the next auto-round; it only ever ASKS when NO verifier is configured at all.

Pinned here so neither can come back.
"""
import json
import os
import sys
import tempfile

# ISOLATION (2026-12-19): this pin writes a fixture under `~/.longrun/data/goals`
# to prove a `~` citation of an EXISTING file is accepted. `~` must resolve to a
# THROWAWAY home, never the operator's live `~/.longrun` — the battery's home
# tripwire rightly refuses such a write, and a probe file must not land in real
# user data. Redirect HOME *before* importing the code under test so
# `os.path.expanduser('~')` — in this file and inside `goal.py` — agree on ONE
# scratch home.
HOME = tempfile.mkdtemp(prefix="goalhome-")
os.environ["HOME"] = HOME
os.makedirs(os.path.join(HOME, ".longrun", "data", "goals"), exist_ok=True)

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, 'src'))

PASS, FAIL = [], []


def check(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print("%-5s %s%s" % ("PASS" if ok else "FAIL", name,
                         ("  [" + str(detail)[:160] + "]") if detail else ""))


from longrun.plan import goal as G  # noqa: E402

# ---------------------------------------------------------------- A: `~` paths

home = os.path.expanduser('~')
real = os.path.join(home, '.longrun')
check('A0 the home data dir exists (fixture sanity)', os.path.isdir(real), real)

claim = G._path_candidate('~/.longrun/data/goals/x.json')
check('A1 a ~ citation is still recognised as a PATH claim', bool(claim), repr(claim))

# The resolver must expand `~` before deciding it is absolute. A `~` string left
# verbatim is not absolute, so it was joined to the workspace and vanished.
expanded = os.path.expanduser(claim) if claim else ""
check('A2 the ~ claim expands under $HOME (not the workspace)',
      bool(expanded) and expanded.startswith(home), expanded)

check('A3 the expansion is absolute so the workspace join is skipped',
      os.path.isabs(expanded), expanded)

# THE REAL PIN: the artefact layer must ACCEPT a ~ citation of a file that
# exists. This exercises the code (`_check_artifacts`), not `os.path.expanduser`
# in the test, so a resolver that leaves `~` verbatim fails here.
from longrun.plan import taskgraph as _TG  # noqa: E402

SID_A = 'acc-4b7e1d2c9a05-a'
if os.path.exists(G.path(SID_A)):
    os.remove(G.path(SID_A))

probe = os.path.join(home, '.longrun', 'data', 'goals')
os.makedirs(probe, exist_ok=True)
names = sorted(n for n in os.listdir(probe) if n.endswith('.json')) if os.path.isdir(probe) else []
# FIXTURE, owned by this test: the live home may hold no goal yet, so CITING one
# must not depend on it. If none exists, write ONE real file under ~ and cite it
# (removed in cleanup below). It is the subject of the probe, not a source.
_created = None
if not names:
    _created = os.path.join(probe, 'acc-4b7e1d2c9a05-fixture.json')
    with open(_created, 'w', encoding='utf-8') as _f:
        json.dump({'session': 'acc-4b7e1d2c9a05-fixture'}, _f)
    names = ['acc-4b7e1d2c9a05-fixture.json']
check('A4a a real ~ file exists to cite (fixture sanity)', bool(names), probe)

if names:
    cited = '~/.longrun/data/goals/' + names[0]
    g = _TG.load(SID_A) or _TG.ensure(SID_A)
    _TG.add_node(g, 'cite a ~ path that exists')
    _TG.save(g)
    g = _TG.load(SID_A)
    for nid in [n.get('id') for n in _TG.plan_nodes(g) if n.get('status') != 'done']:
        _TG.complete_node(g, nid, evidence='cited an existing home file', sources=[cited])
    _TG.save(g)

    ws = ROOT
    ok, missing = G._check_artifacts(SID_A, ws)
    check('A4b _check_artifacts ACCEPTS an existing ~ citation', ok, missing[:2])

    _TG.reset(SID_A)
    if os.path.exists(G.path(SID_A)):
        os.remove(G.path(SID_A))
if _created and os.path.exists(_created):
    os.remove(_created)

# A workspace-relative path must keep resolving (no regression).
c = G._path_candidate('src/longrun/plan/goal.py')
check('A5 a workspace-relative path still resolves',
      bool(c) and not os.path.isabs(c), repr(c))

# A command / prose must still NOT be treated as a path (no regression).
check('A6 a shell command is still not a path claim',
      G._path_candidate('git log -1 --format=%h') == "")

# ---------------------------------------------------- B: missing artefact stop

# With the judge CONFIGURED, a missing artefact must be reported as missing work
# (`goal_unverified`), never as "no goal-level verifier is configured".
#
# The branch reads the checks of the stored verdict; reproduce that shape exactly:
# artefacts failed, so no judge layer ran.
import inspect  # noqa: E402
src = inspect.getsource(G.continue_after_verification)

check('B1 continue_after_verification is available to pin',
      'goal_unverified' in src and 'no_verifier' in src)

# The guard must DISTINGUISH "a layer had a gap" from "no verifier exists".
# Reading the config is NOT enough: the judge can be enabled and still be skipped
# precisely because the artefact layer already found missing work.
check('B2 the no_verifier branch looks at whether a LAYER found a gap',
      '_artefact_gap' in src,
      'the branch must not infer "no verifier" from a skipped layer')

# End-to-end on a throwaway session: plan complete, cited artefact missing.
SID = 'acc-4b7e1d2c9a05'
REC_PATH = G.path(SID)
if os.path.exists(REC_PATH):
    os.remove(REC_PATH)

from longrun.plan import taskgraph as TG  # noqa: E402

# FIXTURE, deliberately ABSENT: this is the subject of the test, not a source.
# The name is BUILT here so it is never mistaken for a citation of a real file,
# and the assertion below states the fixture's contract out loud.
GHOST_NAME = 'no-such-artefact-' + '4b7e1d2c9a05' + '.txt'
GHOST = os.path.join(home, GHOST_NAME)
if os.path.exists(GHOST):
    os.remove(GHOST)
check('B0 the ghost fixture is ABSENT by design (it is the missing artefact)',
      not os.path.exists(GHOST), GHOST)

rec = G.start(SID, 'Create a file that does not exist.')
check('B3 goal started for the end-to-end probe', bool(rec) and rec.get('status') == 'active')

graph = TG.load(SID) or TG.ensure(SID)
TG.add_node(graph, 'claim an artefact that is not there')
TG.save(graph)
graph = TG.load(SID)
ids = [n.get('id') for n in TG.plan_nodes(graph) if n.get('status') != 'done']
for nid in ids:
    TG.complete_node(graph, nid,
                     evidence='wrote the file',
                     sources=['~/' + GHOST_NAME])
TG.save(graph)

prog = G.progress(SID)
check('B4 the plan reads COMPLETE with an unprovable step', prog.get('complete') is True, prog)

verdict = G.verify(SID)
check('B5 verify() refuses the goal', verdict.get('verified') is False)

checks = {str(c.get('layer')) for c in (verdict.get('checks') or []) if isinstance(c, dict)}
check('B6 the failing layer is artefacts (the judge had a gap to look at)',
      'artefacts' in checks and 'judge' not in checks, sorted(checks))

decision = G.continue_after_verification(SID)
check('B7 the stop names MISSING WORK, not a missing verifier',
      decision.get('reason') != 'no_verifier', decision.get('reason'))
# 2026-12-13 (operator: "after a goal if not achieved the LLM shall continue"): a
# missing artefact is WORK, not a question for the human — the goal CONTINUES and
# reserves the next auto-round instead of pausing with an ask.
check('B8 it CONTINUES instead of asking the human',
      decision.get('continue') is True and not decision.get('ask'), decision)
check('B9 it DOES auto-reschedule (a fresh round is reserved)',
      decision.get('round') == 1, decision.get('round'))

final = G.load(SID)
check('B10 the goal stays ACTIVE (not abandoned, not silently looping)',
      final.get('status') == 'active', final.get('status'))
check('B11 the note does NOT blame the configuration',
      'no goal-level verifier is configured' not in str(final.get('note') or ''),
      str(final.get('note'))[:120])
check('B12 the auto-round counter advanced', int(final.get('auto_rounds') or 0) == 1,
      final.get('auto_rounds'))

# cleanup the throwaway record
if os.path.exists(REC_PATH):
    os.remove(REC_PATH)
TG.reset(SID)

print()
print('%d/%d PASS' % (len(PASS), len(PASS) + len(FAIL)))
sys.exit(0 if not FAIL else 1)
