#!/usr/bin/env python3
"""b032a1b2c3d4 — BUG-032: unrestricted parent's child can nest to the cap.

None means unrestricted (ARCHITECTURE.md), not unknown. Before the fix,
spawn() refused a grandchild spawn with 'delegation authority unavailable
(fail-closed)' whenever parent_allow resolved to None and _parent_depth>0,
conflating a legitimately unrestricted child run (tool_allow is None on
its RunState) with an orphan parent whose grant cannot be resolved.
Depth is bounded separately by depth_allowed()/subagent_max_depth=3:
depths 1 and 2 spawn, depth 3 is refused naming the cap. An orphan
parent (depth recorded, no run/_AUTH/session role) must still fail closed.

Note: do NOT collect() a child before spawning from it — collect pops
_DEPTH (JAG-431r4b), so depth checks must happen while the child is live.

Run: python3 tests/acceptance/b032a1b2c3d4_nesting_depth_unrestricted.py
"""
import os, sys, tempfile
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix='bug032-')
for _k in ('CONFIG_DIR','SESSIONS_DIR','GRAPH_DIR','EDITS_DIR','RUNS_DIR','DATA_DIR','THREADS_DIR','COSTS_DIR','MEMORY_DIR','SUBAGENT_DIR'):
    os.environ['LONGRUN_'+_k] = os.path.join(TMP,_k); os.makedirs(os.environ['LONGRUN_'+_k], exist_ok=True)
os.environ['LONGRUN_DB'] = os.path.join(TMP,'events.db')
sys.path.insert(0, os.path.join(REPO,'src'))
from longrun.tools import registry
registry._external_tools = lambda: {}
from longrun.core import api_v02
from longrun.agent import subagent as SUB
RESULTS=[]
def check(name, ok, detail=''):
    RESULTS.append(bool(ok)); print(('PASS ' if ok else 'FAIL ')+name+((' :: '+str(detail)) if detail else ''))
api_v02.agent_run_v2 = lambda *a, **k: {'ok':True,'status':'done','summary':'fake','trace':[]}
parent = api_v02.new_run('top goal')
parent.tool_allow = None
check('top parent depth is 0', SUB.depth_of(parent.id)==0, SUB.depth_of(parent.id))
out1 = SUB.spawn('child', parent_run_id=parent.id, depth=SUB.depth_of(parent.id)+1)
check('depth1 child of unrestricted parent spawns', bool(out1.get('subagent_id')), out1)
ids=[]
if out1.get('subagent_id'):
    ids.append(out1['subagent_id'])
    child = api_v02.run_get(out1['run_id'])
    check('depth1 child is unrestricted (tool_allow None)', getattr(child,'tool_allow',None) is None, getattr(child,'tool_allow',None))
    check('depth1 child recorded at depth 1 (before collect)', SUB.depth_of(out1['run_id'])==1, SUB.depth_of(out1['run_id']))
    out2 = SUB.spawn('grandchild', parent_run_id=out1['run_id'], depth=SUB.depth_of(out1['run_id'])+1)
    check('depth2 grandchild of unrestricted child spawns (BUG-032)', bool(out2.get('subagent_id')), out2.get('error'))
    if out2.get('subagent_id'):
        ids.append(out2['subagent_id'])
        check('depth2 grandchild recorded at depth 2 (before collect)', SUB.depth_of(out2['run_id'])==2, SUB.depth_of(out2['run_id']))
        out3 = SUB.spawn('great-grandchild', parent_run_id=out2['run_id'], depth=SUB.depth_of(out2['run_id'])+1)
        check('depth3 spawn refused beyond cap naming it', not out3.get('subagent_id') and 'cap 3' in str(out3.get('error')), out3.get('error'))
    else:
        check('depth3 spawn refused beyond cap naming it', False, 'no depth2 run to spawn from')
else:
    check('depth2 grandchild of unrestricted child spawns (BUG-032)', False, 'no depth1 run')
    check('depth3 spawn refused beyond cap naming it', False, 'no depth2 run')
for _sid in ids:
    try: SUB.collect(_sid, timeout=10)
    except Exception: pass
SUB._DEPTH['orphan_parent_bug032'] = 1
res = SUB.spawn('child', parent_run_id='orphan_parent_bug032', depth=2)
check('orphan parent with unknown grant still fails closed', not res.get('subagent_id') and 'fail-closed' in str(res.get('error')), res.get('error'))
print('\n%d/%d checks passed' % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
