#!/usr/bin/env python3
"""27c4744f99f1 — unified review findings 1-9 (runtime).

1 httpapi boot passes before=<boot ts> to resume_parked.
2 resume_parked bounded: background daemon sweep + per-run timeout, shape kept.
3 max_n=0 (explicit None check, not `or`) disables sweep; httpapi 0 not forced to 3.
4 _readback_since walks user messages skipping interleaved system/tool entries.
5 fresh non-continuation last user msg returns now even with goal_mode=True.
6 _pendingDrop removes only most recent entry for exact sid; falsy sid no-op.
7 painted pending entries kept until expiry/server-confirm, not spliced on 1st reconcile.
8 failed queue head parked (rotated), subsequent items flush.
9 _pendingDrop by stable pending id captured at add-time.
Deterministic: temp dirs, monkeypatched resume, node eval. No model/network.
Run: python3 tests/acceptance/27c4744f99f1_review_findings_runtime_resume_readback_pending_queue.py
"""
import json, os, shutil, subprocess, sys, tempfile, time
TMP=tempfile.mkdtemp(prefix="sf-review-runtime-")
SUBDIR=os.path.join(TMP,"subagents"); os.makedirs(SUBDIR,exist_ok=True)
for _k in ("CONFIG_DIR","SESSIONS_DIR","EDITS_DIR","RUNS_DIR","GRAPH_DIR","ROLES_DIR","DATA_DIR"):
    _v=os.path.join(TMP,"state",_k.lower()); os.makedirs(_v,exist_ok=True); os.environ["LONGRUN_"+_k]=_v
os.environ["LONGRUN_SUBAGENT_DIR"]=SUBDIR
os.environ["LONGRUN_DB"]=os.path.join(TMP,"state","events.db")
REPO=os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0,os.path.join(REPO,"src"))
RESULTS=[]
def check(name,ok,detail=""):
    RESULTS.append(bool(ok)); print(("PASS " if ok else "FAIL ")+name+((" :: "+str(detail)[:300]) if detail else ""))
from longrun.core import server as _srv  # noqa
from longrun.agent import agent as AG  # noqa
from longrun.agent import subagent as SUB  # noqa
# --- source pins 1,3 httpapi ---
http=open(os.path.join(REPO,"src/longrun/core/httpapi.py"),encoding="utf-8").read()
check("1a httpapi captures boot ts before sweep", "_boot_ts = time.time()" in http)
check("1b httpapi passes before=_boot_ts background=True", "resume_parked(before=_boot_ts, background=True" in http)
check("3a httpapi explicit None not or-3", "_cfg_max is None" in http and 'get("restart_resume_max", 3) or 3' not in http)
subsrc=open(os.path.join(REPO,"src/longrun/agent/subagent.py"),encoding="utf-8").read()
check("2a background daemon thread", 'name="resume-parked-sweep"' in subsrc and "daemon=True" in subsrc)
check("2b per-run timeout join", "_th.join(_join_s)" in subsrc and "resume timeout" in subsrc)
check("3b subagent explicit None", "3 if max_n is None else int(max_n)" in subsrc)
# --- behaviour resume_parked ---
SUB.SUBAGENT_DIR=SUBDIR
calls=[]
def _fake_resume(sid,goal,**kw):
    calls.append(sid); return {"run_id":"run-"+sid}
SUB.resume=_fake_resume
def _park(sid,created):
    json.dump({"id":sid,"goal":"do "+sid,"termination":"parked","created":created,"parent":"p1"},open(os.path.join(SUBDIR,sid+".json"),"w"))
_park("old1",1000.0); _park("old2",1001.0); _park("new1",9999999999.0)
r=SUB.resume_parked(before=2000.0,max_n=0)
check("3c max_n=0 disables sweep", r=={"resumed":[],"skipped":[]} and not calls, (r,calls))
r=SUB.resume_parked(before=2000.0,max_n=3)
check("1c before cuts off this-boot parked record", [x["id"] for x in r["resumed"]]==["old1","old2"], r)
calls.clear()
# timeout: slow resume
def _slow(sid,goal,**kw):
    time.sleep(0.6); return {"run_id":"late"}
SUB.resume=_slow
t0=time.time(); r=SUB.resume_parked(before=2000.0,max_n=1,timeout_s=0.05); dt=time.time()-t0
check("2c per-run timeout bounds sweep", dt<0.5 and r["skipped"] and r["skipped"][0]["why"]=="resume timeout", (dt,r))
SUB.resume=_fake_resume; calls.clear()
# 2026-12-31 (7f3a9c1d2e4b review): a timed-out resume now KEEPS its claim
# until the thread finishes, so the background sweep below must use fresh
# records — the timed-out ids stay claimed and are never double-spawned.
_park("bg1",1000.0); _park("bg2",1001.0)
done=[]
r=SUB.resume_parked(before=2000.0,max_n=2,background=True,on_done=lambda x: done.append(x))
check("2d background returns immediately shape+flag", r.get("background") is True and r.get("resumed")==[] and "skipped" in r, r)
for _ in range(50):
    if done: break
    time.sleep(0.05)
check("2e background on_done delivers resumed", done and len(done[0].get("resumed",[]))==2, done)
# --- _readback_since findings 4,5 ---
T0=1700000000.0; REM="The previous turn closed with these items still OPEN (its own REMAINS block). Continue"
def _msgs(rows): return [{"role":r,"content":c,"ts":t,**({"sender":s} if s else {})} for r,c,t,s in rows]
s={"messages":_msgs([("user","write report.md",T0,None),("system","note",T0+5,None),("assistant","partial",T0+10,None),("tool","out",T0+12,None),("user",REM,T0+20,"remains")])}
check("4 interleaved system/tool skipped -> chain start", AG._readback_since(s,REM)==T0, AG._readback_since(s,REM))
s2={"messages":_msgs([("user","write report.md",T0,None),("assistant","x",T0+10,None),("user","fresh request",T0+40,None)])}
before=time.time(); got=AG._readback_since(s2,"fresh request",goal_mode=True)
check("5 goal_mode+fresh non-cont -> now not msg ts", got>=before-5 and got!=T0+40, got)
# --- JS findings 6-9 ---
trans=open(os.path.join(REPO,"webui/assets/app/05-transcript.js"),encoding="utf-8").read()
send=open(os.path.join(REPO,"webui/assets/app/08-slash-send.js"),encoding="utf-8").read()
check("7 painted kept not spliced", "if (p._painted) { who(" in trans and "if (p._painted) { _pendingUser.splice" not in trans)
check("8 failed head parked rotation", "q.push(q.shift())" in trans and "if (q[0] && q[0]._failed) return;" not in trans)
check("9 pending id captured and used", "const _pendingId = _pendingUserAdd" in send and "_pendingDrop(turnSession" in send and "_pendingId" in send.split("_pendingDrop(turnSession")[1][:120])
node=shutil.which("node"); check("JS0 node present", bool(node))
if node:
    i=trans.find("function _pendingDrop(sid, text")
    fn=trans[i:trans.find("\n}\n",i)+3] if i>=0 else ""
    js="let _pendingUser=[{sid:'s1',text:'hi',ts:1,id:'a'},{sid:'s1',text:'hi',ts:2,id:'b'},{sid:'s2',text:'hi',ts:3,id:'c'}];\n"+fn+"\n_pendingDrop('s1','hi'); console.log(JSON.stringify(_pendingUser.map(p=>p.id))); _pendingDrop(null,'hi'); console.log(JSON.stringify(_pendingUser.map(p=>p.id))); _pendingDrop('s2','whatever','c'); console.log(JSON.stringify(_pendingUser.map(p=>p.id)));"
    with tempfile.NamedTemporaryFile("w",suffix=".js",delete=False) as f: f.write(js); jf=f.name
    p=subprocess.run([node,jf],capture_output=True,text=True,timeout=30)
    lines=p.stdout.strip().splitlines()
    check("6a only most recent matching for exact sid", lines[:1]==['["a","c"]'], (lines,p.stderr[:200]))
    check("6b falsy sid wipes nothing", lines[1:2]==['["a","c"]'], lines)
    check("9a drop by stable id", lines[2:3]==['["a"]'], lines)
print("---"); print("\n27c4744f99f1: %d/%d PASS"%(sum(RESULTS),len(RESULTS)))
sys.exit(0 if all(RESULTS) and RESULTS else 1)
