#!/usr/bin/env python3
"""0530abcdef123 — autodebug 20270101-0530: the read-back must anchor on the
CHAIN even when internal harness rows sit between the real user messages.

Live shape (session `telegram`, measured): the transcript carries internal
``user`` rows (tool observations, closure checks) with NO ``ts`` and NO
``sender`` interleaved between the real messages. ``_readback_since`` built
its user-message index over ALL user rows, so the chain walk landed on an
internal closure-check row, read its missing ``ts`` as ``time.time()``, and
returned "now" — the clamp to ``chain_since`` became a no-op and
``artifacts.nothing_written`` falsely claimed "you have written NO file" for
a deliverable written in the previous round of the same chain.

  A  _readback_since ignores internal rows -> chain start (first real user ts).
  B  continuation + previous-round file -> NO false NO-file claim, via the
     exact chat_once wiring (since=_readback_since(...), chain_since=since).
  C  ordinary turn, nothing written -> the claim still fires.
  D  continuation + only a stale file (before chain start) -> claim fires.
  E  a continuation recognised by content prefix alone (sender lost) -> chain.

Deterministic: temp dirs, os.utime, no model/network/server.
Run: python3 tests/acceptance/0530abcdef123_readback_chain_anchor_ignores_internal_rows.py
"""
import os, sys, tempfile, time
TMP = tempfile.mkdtemp(prefix="sf-readback-chain-internal-")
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
sess=stores.get_or_create_session("chain-readback-internal-1","chain"); sess["workspace"]=WS; stores.save_session(sess); sess=stores.load_session(sess["id"])
T0=1700000000.0
REM="The previous turn closed with these items still OPEN (its own REMAINS block). Continue working on them"
def _live_msgs(sender="remains"):
    # The measured telegram shape: an internal closure-check user row (no ts,
    # no sender) sits between the real request and the remains continuation.
    return [
        {"role":"user","content":"write report.md","ts":T0},
        {"role":"assistant","content":"partial","ts":T0+10},
        {"role":"user","internal":True,"content":"[harness] Closure check (harness — do not skip). "+REM},
        {"role":"assistant","content":"still partial","ts":T0+15},
        {"role":"user","content":REM,"ts":T0+20,"sender":sender},
    ]
def _state(chain=None):
    st={"left":1,"wrote":False,"opaque":False,"paths":set()}
    if chain is not None: st["chain_since"]=chain
    return st
def _write(name, mtime):
    p=os.path.join(WS,name); open(p,"w").write("a,b\n1,2\n"); os.utime(p,(mtime,mtime)); return p
# A: chain anchor ignores internal rows
s=dict(sess); s["messages"]=_live_msgs()
got=AG._readback_since(s,REM)
check("A1 internal rows ignored -> chain start T0", got==T0, got)
# B: previous-round file suppresses the false claim through the real wiring
_write("report.md", T0+25)
since=AG._readback_since(s,REM)
txt=AG._deliverable_review_text(sess,"write report.md",since,_state(chain=since)) or ""
check("B1 continuation: previous-round file suppresses NO-file claim", "you have written NO file" not in txt, txt[:250])
# C: ordinary turn, nothing written -> claim still fires
os.remove(os.path.join(WS,"report.md"))
txt=AG._deliverable_review_text(sess,"write report.md",time.time(),_state()) or ""
check("C1 ordinary turn with nothing written still claims NO file", "you have written NO file" in txt, txt[:250])
# D: stale file before chain start -> claim still fires (guard not neutered)
_write("report.md", T0-100)
since=AG._readback_since(s,REM)
txt=AG._deliverable_review_text(sess,"write report.md",since,_state(chain=since)) or ""
check("D1 continuation + stale-only file still claims NO file", "you have written NO file" in txt, txt[:250])
os.remove(os.path.join(WS,"report.md"))
# E: continuation by content prefix alone (sender lost in a restored transcript)
s2=dict(sess); s2["messages"]=_live_msgs(sender=None)
got2=AG._readback_since(s2,REM)
check("E1 prefix-only continuation -> chain start T0", got2==T0, got2)
print("---"); ok=sum(results); print("\n0530abcdef123: %d/%d PASS"%(ok,len(results))); sys.exit(0 if ok==len(results) else 1)
