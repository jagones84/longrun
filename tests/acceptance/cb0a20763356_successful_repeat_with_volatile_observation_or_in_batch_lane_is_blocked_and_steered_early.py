#!/usr/bin/env python3
"""cb0a20763356 — SUCCESSFUL verbatim repeat blocked/steered early even when
observation is VOLATILE or call arrives inside a BATCH.

WHY (operator screenshot 2026-12-25): turn re-issued identical successful
calls (sessions.list/agent.list/fs.read) 87 rounds / 7.16M tok. Existing
guard (_same_obs_n) only counts byte-identical observations, and batch lane
(_apply_chat_batch) never reaches guard. Volatile fields (age/run id) reset
counter forever; batch bypasses entirely.

Contract (repeat_success_cap=3, blocked_repeat_cap=2):
 A volatile: executed <=cap+1, CALL BLOCKED steer, stops same_call_repeat only past blocked cap
 B batch lane: same bound for tool items inside batch
 C recovery after steer -> goal_reached
 D polling safety: materially changed obs is progress -> no block

Deterministic: scripted model + stubbed gate, temp dirs, no network.
Run: python3 tests/acceptance/cb0a20763356_successful_repeat_with_volatile_observation_or_in_batch_lane_is_blocked_and_steered_early.py
"""
import atexit, os, shutil, sys, tempfile
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="lr-cb0a-")
atexit.register(lambda: shutil.rmtree(TMP, ignore_errors=True))
for _k in ("CONFIG_DIR","SESSIONS_DIR","GRAPH_DIR","EDITS_DIR","RUNS_DIR","WORKSPACES_ROOT","THREADS_DIR","DATA_DIR","COSTS_DIR"):
    _p=os.path.join(TMP,_k.lower()); os.environ["LONGRUN_"+_k]=_p; os.makedirs(_p,exist_ok=True)
os.environ["LONGRUN_DB"]=os.path.join(TMP,"events.db"); os.environ["LONGRUN_OFFLINE"]="1"
os.environ["LONGRUN_CHAT_TOOL_STEPS"]="30"; os.environ["LONGRUN_CHAT_TOOL_ITERS"]="60"
os.environ["LONGRUN_REPEAT_SUCCESS_CAP"]="3"; os.environ["LONGRUN_BLOCKED_REPEAT_CAP"]="2"
CAP,BLOCKED_CAP=3,2
sys.path.insert(0,os.path.join(REPO,"src"))
from longrun.tools import registry
registry._external_tools=lambda:{}
from longrun.core import server
from longrun.agent import agent as A
RESULTS=[]
def check(name,ok,detail=""):
    RESULTS.append(bool(ok)); print(("PASS " if ok else "FAIL ")+name+((" :: %s"%(detail,)) if detail else ""))
def _call(cmd): return '{"action":"tool","tool":"shell","args":{"command":"%s"}}'%cmd
SAME=_call("echo same"); DIFF=_call("echo other")
BATCH=('{"action":"batch","calls":['
 '{"action":"tool","tool":"shell","args":{"command":"echo same"}},'
 '{"action":"tool","tool":"shell","args":{"command":"echo other"}}]}')
def run_turn(sid,script,obs_for=None):
    state={"n":0}; executed=[]; per={}
    def fake_stream(msgs,model,role,on_delta,usage=None,cancel=None,**kw):
        text=script(state["n"]); state["n"]+=1; on_delta("answer",text); return text,"",model
    def fake_gated(tool,args,**kw):
        cmd=(args or {}).get("command") or ""; executed.append("%s:%s"%(tool,cmd)); per[cmd]=per.get(cmd,0)+1
        body=obs_for(cmd,per[cmd]) if obs_for else cmd
        obs="[shell] exit=0 backend=stub sandboxed=False\nstdout: %s"%body
        return {"status":"executed","observation":obs,"result":{"ok":True,"exit_code":0,"stdout":body,"stderr":"","backend":"stub"}}
    events=[]; server.stream_with_fallback=fake_stream; server.api_v02.gated_call=fake_gated
    server.chat_once({"id":sid,"messages":[],"workspace":""},"read session A10 todos",model="mock",on_delta=lambda c,t:None,on_event=lambda kind,**d:events.append((kind,d)))
    return events,executed
def steers(events): return [d for k,d in events if k=="harness.inject" and "CALL BLOCKED" in (d.get("text") or "")]
def stop_reason(sid):
    sess=server.load_session(sid) or {}; return ((sess.get("messages") or [{}])[-1]).get("stop_reason")
def _volatile(cmd,nth): return "age=%ds run=abcdef123456%d rows=3"%(nth,nth)
evA,exA=run_turn("cb0a-A",lambda n:SAME,obs_for=_volatile)
same_A=[c for c in exA if c.endswith("echo same")]
check("A1 volatile repeat executed at most cap+1 times, then blocked",len(same_A)==CAP+1,"executed=%d"%len(same_A))
check("A2 CALL BLOCKED steer handed back",len(steers(evA))>=1,"steers=%d"%len(steers(evA)))
check("A3 turn does NOT stop same_call_repeat past blocked cap (abolished 2026-12-26)",stop_reason("cb0a-A")!="same_call_repeat",stop_reason("cb0a-A"))
evB,exB=run_turn("cb0a-B",lambda n:BATCH)
same_B=[c for c in exB if c.endswith("echo same")]
check("B1 batched repeat executed at most cap+1 times, then blocked",len(same_B)==CAP+1,"executed=%d all=%s"%(len(same_B),exB))
check("B2 CALL BLOCKED steer handed back for batch",len(steers(evB))>=1,"steers=%d"%len(steers(evB)))
check("B3 turn does NOT stop same_call_repeat past blocked cap (abolished 2026-12-26)",stop_reason("cb0a-B")!="same_call_repeat",stop_reason("cb0a-B"))
def script_c(n):
    if n<5: return SAME
    if n==5: return DIFF
    return "Done: read the todos."
evC,exC=run_turn("cb0a-C",script_c,obs_for=_volatile)
check("C1 volatile repeat steered",len(steers(evC))>=1,"steers=%d"%len(steers(evC)))
check("C2 model then ran DIFFERENT call",any(c.endswith("echo other") for c in exC),exC)
check("C3 turn RECOVERS goal_reached",stop_reason("cb0a-C")=="goal_reached",stop_reason("cb0a-C"))
def _poll(cmd,nth): return "state=running" if nth==1 else "state=done"
def script_d(n):
    return SAME if n<2 else "Done: poll finished."
evD,exD=run_turn("cb0a-D",script_d,obs_for=_poll)
check("D1 both polls executed",len([c for c in exD if c.endswith("echo same")])==2,exD)
check("D2 no CALL BLOCKED for genuine polling",len(steers(evD))==0,"steers=%d"%len(steers(evD)))
check("D3 turn closes goal_reached",stop_reason("cb0a-D")=="goal_reached",stop_reason("cb0a-D"))
print("\n%d/%d PASS"%(sum(RESULTS),len(RESULTS))); sys.exit(0 if all(RESULTS) else 1)
