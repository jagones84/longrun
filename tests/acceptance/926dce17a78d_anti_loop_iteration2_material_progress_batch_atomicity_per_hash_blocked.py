#!/usr/bin/env python3
"""926dce17a78d — anti-loop iteration2: material progress, batch atomicity, per-hash blocked.

WHY (evolve.review criticals on cd48c91e):
 1. _obs_identity masked EVERY number/hex, so rows=3 vs rows=100 counted same -> false blocks. Only volatile fields may be masked.
 2. Batch check-then-execute not atomic: duplicates in ONE parallel batch all pass.
 3. Blocked/progress per batch ROUND: progressing sibling reset blocked counter, mixed batch never stopped.
Contract: A material-only changes execute freely; B one batch same call x3 executes <=cap+1; C mixed batch NEVER stops same_call_repeat (2026-12-26: the batch stop is abolished — forgiven, warned, recorded, budget-bounded).
"""
import atexit, os, shutil, sys, tempfile
REPO=os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP=tempfile.mkdtemp(prefix="lr-926d-")
atexit.register(lambda:shutil.rmtree(TMP,ignore_errors=True))
for _k in ("CONFIG_DIR","SESSIONS_DIR","GRAPH_DIR","EDITS_DIR","RUNS_DIR","WORKSPACES_ROOT","THREADS_DIR","DATA_DIR","COSTS_DIR"):
    _p=os.path.join(TMP,_k.lower());os.environ["LONGRUN_"+_k]=_p;os.makedirs(_p,exist_ok=True)
os.environ["LONGRUN_DB"]=os.path.join(TMP,"events.db");os.environ["LONGRUN_OFFLINE"]="1"
os.environ["LONGRUN_CHAT_TOOL_STEPS"]="30";os.environ["LONGRUN_CHAT_TOOL_ITERS"]="60"
os.environ["LONGRUN_REPEAT_SUCCESS_CAP"]="3";os.environ["LONGRUN_BLOCKED_REPEAT_CAP"]="2"
CAP=3
sys.path.insert(0,os.path.join(REPO,"src"))
from longrun.tools import registry
registry._external_tools=lambda:{}
from longrun.core import server
from longrun.agent import agent as A
RESULTS=[]
def check(n,ok,d=""):
    RESULTS.append(bool(ok));print(("PASS " if ok else "FAIL ")+n+((" :: %s"%(d,)) if d else ""))
I=A._obs_identity
check("U1 age-only same", I("age=5s rows=3")==I("age=99s rows=3"))
check("U2 run-id-only same", I("run_id=abc123 rows=3")==I("run_id=xyz789 rows=3"))
check("U3 timestamp-only same", I("ts=2026-12-25T01:02:03Z rows=3")==I("ts=2026-12-25T09:08:07Z rows=3"))
check("U4 elapsed-only same", I("elapsed=1.2s rows=3")==I("elapsed=9.8s rows=3"))
check("U5 count MATERIAL", I("rows=3")!=I("rows=100"))
check("U6 hash MATERIAL", I("hash=abcdef123456")!=I("hash=999999999999"))
check("U7 percent MATERIAL", I("pct=40%")!=I("pct=90%"))
check("U8 word MATERIAL", I("state=running")!=I("state=done"))
def _call(c): return '{"action":"tool","tool":"shell","args":{"command":"%s"}}'%c
SAME=_call("echo same")
def _tool(c): return '{"action":"tool","tool":"shell","args":{"command":"%s"}}'%c
def _batch(items): return '{"action":"batch","calls":[%s]}'%",".join(items)
def run_turn(sid,script,obs_for=None):
    st={"n":0};ex=[];per={}
    def fs(msgs,model,role,od,usage=None,cancel=None,**kw):
        t=script(st["n"]);st["n"]+=1;od("answer",t);return t,"",model
    def fg(tool,args,**kw):
        cmd=(args or {}).get("command") or "";ex.append(cmd);per[cmd]=per.get(cmd,0)+1
        body=obs_for(cmd,per[cmd]) if obs_for else cmd
        return {"status":"executed","observation":"[shell] exit=0\nstdout: %s"%body,"result":{"ok":True,"exit_code":0,"stdout":body,"stderr":"","backend":"stub"}}
    ev=[];server.stream_with_fallback=fs;server.api_v02.gated_call=fg
    server.chat_once({"id":sid,"messages":[],"workspace":""},"task",model="mock",on_delta=lambda c,t:None,on_event=lambda k,**d:ev.append((k,d)))
    return ev,ex
def steers(ev): return [d for k,d in ev if k=="harness.inject" and "CALL BLOCKED" in (d.get("text") or "")]
def stop(sid):
    s=server.load_session(sid) or {};return ((s.get("messages") or [{}])[-1]).get("stop_reason")
def _mat(cmd,nth): return "rows=%d hash=%012d"%(nth*37,nth*111111)
def script_a(n): return SAME if n<6 else "Done."
evA,exA=run_turn("926d-A",script_a,obs_for=_mat)
check("A1 material changes all executed",len([c for c in exA if c=="echo same"])==6,exA)
check("A2 no steer on material progress",len(steers(evA))==0,"steers=%d"%len(steers(evA)))
check("A3 closes goal_reached",stop("926d-A")=="goal_reached",stop("926d-A"))
B=_batch([_tool("echo same"),_tool("echo same"),_tool("echo same"),_tool("echo other")])
evB,exB=run_turn("926d-B",lambda n:B)
check("B1 duplicate-in-one-batch executed <=cap+1",len([c for c in exB if c=="echo same"])<=CAP+1,"ex=%s"%exB)
check("B2 steered",len(steers(evB))>=1,"steers=%d"%len(steers(evB)))
check("B3 does NOT stop same_call_repeat (abolished 2026-12-26)",stop("926d-B")!="same_call_repeat",stop("926d-B"))
def _mix(cmd,nth):
    if cmd=="echo same": return "age=%ds run_id=run%d rows=3"%(nth,nth)
    return "state=step%d rows=%d"%(nth,nth*10)
C=_batch([_tool("echo same"),_tool("echo other")])
evC,exC=run_turn("926d-C",lambda n:C,obs_for=_mix)
check("C1 mixed batch repeat executed <=cap+1",len([c for c in exC if c=="echo same"])<=CAP+1,"ex=%s"%exC)
check("C2 progressing sibling kept executing",len([c for c in exC if c=="echo other"])>=3,exC)
check("C3 does NOT stop same_call_repeat (abolished 2026-12-26)",stop("926d-C")!="same_call_repeat",stop("926d-C"))
print("\n%d/%d PASS"%(sum(RESULTS),len(RESULTS)));sys.exit(0 if all(RESULTS) else 1)
