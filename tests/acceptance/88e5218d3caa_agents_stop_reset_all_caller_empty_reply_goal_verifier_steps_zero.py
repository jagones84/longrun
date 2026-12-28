#!/usr/bin/env python3
"""Agents stopping for no reason (2026-12-28): reset_all must not abort
caller, empty reply must not close done/goal_reached, goal verifier must
never goal_reached/completed with steps=0 or complete=False."""
import json, os, sys, tempfile
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-agents-stop-")
for _k in ("DATA_DIR","CONFIG_DIR","SESSIONS_DIR","EDITS_DIR","RUNS_DIR","GRAPH_DIR","ROLES_DIR","COSTS_DIR","THREADS_DIR"):
    os.environ["LONGRUN_"+_k] = os.path.join(TMP,_k); os.makedirs(os.path.join(TMP,_k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP,"events.db")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP,"agents.json")
sys.path.insert(0, os.path.join(REPO,"src"))
ROOT,MID,LOW,OTHER = "111111111111","222222222222","333333333333","444444444444"
with open(os.environ["LONGRUN_AGENTS_FILE"],"w") as fh:
    json.dump({"agents":{
        ROOT:{"id":"A1","n":1,"kind":"org","session":ROOT,"name":"Root","reports_to":None},
        MID:{"id":"A2","n":2,"kind":"org","session":MID,"name":"Mid","reports_to":"A1"},
        LOW:{"id":"A3","n":3,"kind":"org","session":LOW,"name":"Low","reports_to":"A2"},
        OTHER:{"id":"A4","n":4,"kind":"org","session":OTHER,"name":"Other","reports_to":None}},"seq":4},fh)
from longrun.core import server as _srv
from longrun.memory import stores, lifecycle as LF
from longrun.plan import goal as goal_mod, keepgoing as kg
from longrun.tools import tools as T
results=[]
def check(n,ok,d=""):
    results.append(bool(ok)); print(("PASS " if ok else "FAIL ")+n+((" :: "+str(d)) if d else ""))
def _mk(sid): stores.save_session({"id":sid,"title":"t","messages":[{"role":"user","content":"work"*20},{"role":"assistant","content":"ok"}]})
for s in (ROOT,MID,LOW,OTHER): _mk(s)
_orig=_srv.list_sessions; _srv.list_sessions=lambda:[{"id":s} for s in (ROOT,MID,LOW,OTHER)]
try: out=T._sessions({"action":"reset_all"},ROOT)
finally: _srv.list_sessions=_orig
check("1a reset_all skipped_self caller", out.get("skipped_self")==ROOT and ROOT not in (out.get("reset") or []), out)
check("1b caller transcript survives", bool((stores.load_session(ROOT) or {}).get("messages")))
check("1c peers reset", set(out.get("reset") or [])=={MID,LOW} and not (stores.load_session(MID) or {}).get("messages"), out)
check("1d sideways skipped", OTHER in [s.get("session") for s in (out.get("skipped") or [])] and bool((stores.load_session(OTHER) or {}).get("messages")), out)
now=1000000.0
try: dec_empty=kg.decide(open_nodes=0,rounds=1,stale=0,started=now,now=now,goal_mode=True,goal_complete=True,goal_verified=True,goal_steps=3,empty_reply=True)
except TypeError: dec_empty={}
check("2a empty_reply decide not goal_reached", dec_empty.get("continue") is False and dec_empty.get("reason")=="empty_reply", dec_empty)
check("2b lifecycle empty_reply=error", LF.end_class("done","empty_reply",{"verified":True,"complete":True,"steps":3})==LF.END_ERROR)
try: dec_zero=kg.decide(open_nodes=0,rounds=1,stale=0,started=now,now=now,goal_mode=True,goal_complete=True,goal_verified=True,goal_steps=0)
except TypeError: dec_zero={}
check("3a decide steps=0 not goal_reached", dec_zero.get("reason")!="goal_reached", dec_zero)
try: dec_ok=kg.decide(open_nodes=0,rounds=1,stale=0,started=now,now=now,goal_mode=True,goal_complete=True,goal_verified=True,goal_steps=3)
except TypeError: dec_ok={}
check("3b decide complete+verified+steps>0 goal_reached", dec_ok.get("reason")=="goal_reached", dec_ok)
check("3c lifecycle verified complete=False steps=0 not reached", LF.end_class(None,"goal_reached",{"verified":True,"complete":False,"steps":0,"open":0})!=LF.END_GOAL_REACHED)
check("3d lifecycle verified complete steps>0 reached", LF.end_class(None,"goal_reached",{"verified":True,"complete":True,"steps":3,"open":0})==LF.END_GOAL_REACHED)
from longrun.core.httpapi import goal_verified
SID="999999999999"; rec=goal_mod.start(SID,"prove the thing")
if rec:
    rec=goal_mod.load(SID) or rec; rec["verification"]={"verified":True,"missing":[],"checks":[],"at":1.0}; goal_mod.save(rec)
prog=goal_mod.progress(SID)
check("3e fixture steps=0 complete=False", prog.get("steps")==0 and prog.get("complete") is False, prog)
check("3f goal_verified rejudges current plan", goal_verified(SID) is False, goal_verified(SID))
st=goal_mod.status(SID)
check("3g status degrades verified steps=0 pursued", not ((st.get("verification") or {}).get("verified")), st.get("verification"))
_ver=goal_mod.verify(SID, judge=False)
check("3h verify() never verified with steps=0/complete=False", _ver.get("verified") is False and (goal_mod.load(SID) or {}).get("status")!="completed", _ver)
print("---"); print("%d/%d PASS"%(sum(results),len(results))); sys.exit(0 if all(results) else 1)
