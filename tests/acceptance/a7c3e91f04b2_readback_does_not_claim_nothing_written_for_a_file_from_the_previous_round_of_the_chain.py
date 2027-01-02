#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a continuation turn must not claim "nothing written" for a file) — pins wording/structure/call-shape in agent; drift reddens it with the behaviour intact
"""a7c3e91f04b2 — a continuation turn must not claim "nothing written" for a file
from the previous round of the SAME chain.

Root cause: the deliverable read-back used ``since = time.time()`` at the start of
EVERY turn (``_deliv_since`` in ``chat_once``). A REMAINS / goal / restart
continuation is a NEW turn for a task whose previous round already wrote the
deliverable, so the file's mtime predates this turn's start and
``artifacts.nothing_written`` falsely told the model it had written NO file.

Fix: ``_readback_since`` returns the CHAIN start (the ts of the first user
message of the continuation chain in the transcript, or the resume checkpoint's
``started_ts``) for continuation turns, and the ordinary turn-start time
otherwise — preserving the mtime rule for ordinary turns.

  A  helper: ordinary turn -> ~now; remains/goal continuation -> chain start;
     resume_ts wins; a fresh operator message after a chain -> ~now.
  B  continuation + file from previous round -> NO false "you have written NO
     file" claim (the previous round file is not this turn's own path, so the
     attribution filter does not name it — but nothing_written must stay silent).
  C  ordinary turn, nothing written -> the claim still fires.
  D  continuation + only a STALE file (before chain start) -> claim still fires.
  E  wiring pins in agent.py.

Deterministic: temp dirs, os.utime, no model/network/server.
Run: python3 tests/acceptance/a7c3e91f04b2_readback_does_not_claim_nothing_written_for_a_file_from_the_previous_round_of_the_chain.py
"""
import os, sys, tempfile, time
TMP = tempfile.mkdtemp(prefix="sf-readback-chain-")
for _k in ("CONFIG_DIR","SESSIONS_DIR","EDITS_DIR","RUNS_DIR","GRAPH_DIR","ROLES_DIR","AGENTS_FILE","TEAMS_FILE","WORKSPACES_ROOT","DATA_DIR"):
    _v = os.path.join(TMP,"state",_k.lower()+(".json" if _k.endswith("_FILE") else ""))
    if not _k.endswith("_FILE"): os.makedirs(_v, exist_ok=True)
    os.environ["LONGRUN_"+_k]=_v
os.environ["LONGRUN_DB"]=os.path.join(TMP,"state","events.db")
REPO=os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO,"src"))
from longrun.core import server as _srv  # noqa
from longrun.agent import agent as AG  # noqa
from longrun.memory import stores  # noqa
results=[]
def check(name, ok, detail=""):
    results.append(bool(ok)); print(("PASS " if ok else "FAIL ")+name+((" :: "+str(detail)[:300]) if detail else ""))
WS=os.path.join(TMP,"ws"); os.makedirs(WS, exist_ok=True)
sess=stores.get_or_create_session("chain-readback-1","chain"); sess["workspace"]=WS; stores.save_session(sess); sess=stores.load_session(sess["id"])
T0=1700000000.0
REMAINS_MSG="The previous turn closed with these items still OPEN (its own REMAINS block). Continue"
def _msgs(rows):
    return [{"role":r,"content":c,"ts":t, **({"sender":s} if s else {})} for (r,c,t,s) in rows]
# A helper
check("A0 helper exists", hasattr(AG,"_readback_since"))
if hasattr(AG,"_readback_since"):
    s=dict(sess); s["messages"]=_msgs([("user","write report.md",T0,None),("assistant","done",T0+10,None)])
    before=time.time(); got=AG._readback_since(s,"write report.md"); check("A1 ordinary last-user is not continuation -> ~now (not chain ts)", got>=before-5 and got!=T0, got)
    s["messages"]=_msgs([("user","write report.md",T0,None),("assistant","partial",T0+10,None),("user",REMAINS_MSG,T0+20,"remains")])
    check("A2 remains continuation -> chain start (first user ts)", AG._readback_since(s,REMAINS_MSG)==T0, AG._readback_since(s,REMAINS_MSG))
    s["messages"]=_msgs([("user","goal: write report.md",T0,None),("assistant","partial",T0+10,None),("user","Resume the goal",T0+20,"goal")])
    check("A3 goal continuation -> chain start", AG._readback_since(s,"Resume the goal",goal_mode=True)==T0, AG._readback_since(s,"Resume the goal",goal_mode=True))
    check("A4 resume_ts wins", AG._readback_since(s,"Resume the goal",resume_ts=T0-50,goal_mode=True)==T0-50)
    s["messages"]=_msgs([("user","write report.md",T0,None),("assistant","x",T0+10,None),("user",REMAINS_MSG,T0+20,"remains"),("assistant","y",T0+30,None),("user","a brand new request",T0+40,None)])
    before=time.time(); check("A5 fresh operator message after a chain -> ~now", AG._readback_since(s,"a brand new request")>=before-5)
    s["messages"]=_msgs([("user","write report.md",T0,None),("assistant","x",T0+10,None),("user",REMAINS_MSG,T0+20,"remains"),("assistant","y",T0+30,None),("user",REMAINS_MSG,T0+40,"remains")])
    check("A6 two remains rounds -> still first user ts", AG._readback_since(s,REMAINS_MSG)==T0)
# B/C/D integration via _deliverable_review_text
def _write(name, mtime):
    p=os.path.join(WS,name); open(p,"w").write("a,b\n1,2\n"); os.utime(p,(mtime,mtime)); return p
def _state(chain=None):
    st={"left":1,"wrote":False,"opaque":False,"paths":set()}
    if chain is not None: st["chain_since"]=chain
    return st
# B: file from previous round (mtime after chain start, before this turn)
_write("report.md", T0+15)
txt=AG._deliverable_review_text(sess,"write report.md",T0,_state(chain=T0)) or ""
check("B1 continuation: previous-round file suppresses the false NO-file claim", "you have written NO file" not in txt, txt[:250])
# C: ordinary empty
for f in ("report.md",):
    try: os.remove(os.path.join(WS,f))
    except OSError: pass
txt=AG._deliverable_review_text(sess,"write report.md",time.time(),_state()) or ""
check("C1 ordinary turn with nothing written still claims NO file", "you have written NO file" in txt, txt[:250])
# D: stale file before chain start
_write("report.md", T0-100)
txt=AG._deliverable_review_text(sess,"write report.md",T0,_state(chain=T0)) or ""
check("D1 continuation + stale-only file still claims NO file", "you have written NO file" in txt, txt[:250])
# E wiring
SRC=open(os.path.join(REPO,"src","longrun","agent","agent.py"),encoding="utf-8").read()
check("E1 chat_once uses _readback_since for _deliv_since", "_readback_since(sess, message" in SRC)
check("E2 state carries chain_since", '"chain_since"' in SRC)
print("---"); ok=sum(results); print("\na7c3e91f04b2: %d/%d PASS"%(ok,len(results))); sys.exit(0 if ok==len(results) else 1)
