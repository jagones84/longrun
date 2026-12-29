#!/usr/bin/env python3
"""6352140d9b35 — a no-progress child is nudged, then stopped with work preserved.

WHY (measured in api_v02 JAG-58 guard): the identical-action guard killed a run
on the SECOND identical action, with only a sentinel summary. A subagent child
that spun once lost its usable context: parent/SJ saw `subagent truncated:
termination=no_progress`, the durable record carried no last_error/last_state,
and resume had to start from a bare history slice with no named stopping point.

Contract pinned here:
  A. First identical repeat is NOT executed: a NO_PROGRESS nudge observation is
     fed to the model (agent.no_progress_nudged), the run continues and can
     finish completed on a different action.
  B. Repeating the SAME action again after the nudge stops the run as
     no_progress (bounded, not infinite), publishes agent.no_progress, and the
     result carries last_error + last_state (last action/observation/note).
  C. Malformed/refused actions still never count (83968dc58131/24b1d9a54d04).
  D. Frequency loop-cap stop also carries last_error/last_state.
  E. Subagent verdict/collect/record preserve last_state for a no_progress
     child; the durable _shrink record keeps goal-adjacent state, trace,
     history (resume seed) and names the stopping point.
  F. Parent-facing failure text (agent.py source contract) names the record
     path and last state and the resume/recall instruction.

Deterministic: script= driver, no model/network.
Run: python3 tests/acceptance/6352140d9b35_a_no_progress_child_is_nudged_then_stopped_with_its_record_and_last_state_preserved_for_resume.py
"""
import os, sys, tempfile
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-6352140d9b35-")
for k, sub in (("LONGRUN_CONFIG_DIR","cfg"),("LONGRUN_SESSIONS_DIR","sessions"),("LONGRUN_EDITS_DIR","edits"),("LONGRUN_RUNS_DIR","runs"),("LONGRUN_DATA_DIR","data"),("LONGRUN_GRAPH_DIR","graphs"),("LONGRUN_PROJECTS_DIR","projects"),("LONGRUN_COSTS_DIR","costs")):
    os.environ[k]=os.path.join(TMP,sub)
os.environ["LONGRUN_DB"]=os.path.join(TMP,"events.db")
sys.path.insert(0, os.path.join(REPO,"src"))
from longrun.core import api_v02 as A
from longrun.core import server as srv_mod
from longrun.tools import registry
registry._external_tools = lambda: {}
RESULTS=[]
def check(name, ok, detail=""):
    RESULTS.append(bool(ok)); print(("PASS " if ok else "FAIL ")+name+((" :: "+str(detail)) if detail and not ok else ""))
def _note(d): return {"thought":"t","action":"note","detail":d}
def _done(): return {"thought":"t","action":"finish","summary":"closed the run"}
def _bad(): return {"thought":"t","action":"tool","tool":"calls","args":{"calls":[]}}
def _run(actions, max_steps=12):
    events=[]; orig_srv=A._srv; orig_pub=getattr(srv_mod,"publish",None)
    srv_mod.publish=lambda kind,**d: events.append((kind,d))
    A._srv=lambda: srv_mod
    try:
        out=A.agent_run_v2("6352140d9b35 guard", max_steps=max_steps, model="m", script=list(actions), on_event=lambda k,**d: events.append((k,d)), session=None)
    finally:
        if orig_pub is not None: srv_mod.publish=orig_pub
        A._srv=orig_srv
    return out, events
# A: nudge then recover
out,ev=_run([_note("same spin"),_note("same spin"),_note("changed strategy"),_done()])
check("A1 run completes after nudge on different action", out.get("termination")=="completed", out.get("termination"))
check("A2 agent.no_progress_nudged published", any(k=="agent.no_progress_nudged" for k,_ in ev), [k for k,_ in ev if "no_progress" in k])
check("A3 nudge observation reaches model", any("NO_PROGRESS" in str((e or {}).get("observation") or "") and "Change strategy" in str((e or {}).get("observation") or "") for e in (out.get("trace") or []) if isinstance(e,dict)), out.get("trace"))
check("A4 repeated action not executed twice (only one plain note trace for spin)", sum(1 for e in (out.get("trace") or []) if isinstance(e,dict) and e.get("action")=="note" and e.get("detail")=="same spin" and not e.get("no_progress_nudge"))==1, out.get("trace"))
check("A5 no agent.no_progress stop event on recovery", not any(k=="agent.no_progress" for k,_ in ev), [k for k,_ in ev if "no_progress" in k])
# B: post-nudge repeat stops, preserved
out2,ev2=_run([_note("spin again"),_note("spin again"),_note("spin again"),_done()])
check("B1 post-nudge repeat stops as no_progress", out2.get("termination")=="no_progress", out2.get("termination"))
check("B2 agent.no_progress published on stop", any(k=="agent.no_progress" for k,_ in ev2))
check("B3 result carries last_error", bool(out2.get("last_error")), out2.get("last_error"))
ls=out2.get("last_state") or {}
check("B4 result carries last_state with action/observation", ls.get("last_action")=="note" and bool(ls.get("last_observation") or ls.get("last_note")), ls)
check("B5 summary still names no progress", "no progress" in str(out2.get("summary") or ""), out2.get("summary"))
# C: malformed still skipped
out3,_=_run([_bad(),_bad(),_bad(),_note("working"),_done()])
check("C1 refused actions do not trip guard", out3.get("termination")=="completed", out3.get("termination"))
# D: frequency cap preserves
_orig=A.tool_action; calls=[]
def _fake(st,tool,args,on_event,workspace=None,hist=None):
    calls.append((tool,(args or {}).get("path"))); return ("obs:%s"%(args or {}).get("path"),{"tool":tool,"ok":True})
A.tool_action=_fake
try:
    script=[{"action":"tool","tool":"fs.read","args":{"path":"f%d"%i}} for i in range(55)]
    out4,ev4=_run(script, max_steps=60)
finally:
    A.tool_action=_orig
check("D1 frequency cap stops as no_progress", out4.get("termination")=="no_progress", out4.get("termination"))
check("D2 loop-cap result carries last_state/last_error", bool((out4.get("last_state") or {}).get("last_action")) and bool(out4.get("last_error") or out4.get("summary")), out4.get("last_state"))
# E: subagent verdict/shrink preserve
from longrun.agent import subagent as SA
v_ok,v_err=SA._verdict({"status":"done","termination":"no_progress","summary":"no progress: 'note' repeated","last_error":"obs-spot","last_state":{"last_action":"note","last_observation":"obs-spot","last_note":"spin again"},"trace":[{"action":"note","detail":"spin again","observation":"obs-spot"}]})
check("E1 verdict still not ok for no_progress", v_ok is False, (v_ok,v_err))
check("E2 verdict names preserved last state", "spin again" in v_err or "obs-spot" in v_err, v_err)
shrunk=SA._shrink({"status":"done","termination":"no_progress","summary":"s","last_error":"obs-spot","last_state":{"last_action":"note","last_observation":"obs-spot","last_note":"spin again"},"trace":[{"action":"note","detail":"spin again"}],"history":[{"role":"user","content":"hi"}]})
check("E3 shrink record preserves last_state/last_error", shrunk.get("last_error")=="obs-spot" and (shrunk.get("last_state") or {}).get("last_note")=="spin again", shrunk)
check("E4 shrink keeps history for resume", bool(shrunk.get("history")), shrunk.get("history"))
check("E5 shrink keeps termination", shrunk.get("termination")=="no_progress")
# F: parent failure text source contract
with open(os.path.join(REPO,"src/longrun/agent/agent.py"),encoding="utf-8") as fh: agent_src=fh.read()
check("F1 parent failure names record path", "Full record:" in agent_src.split("This delegated step is NOT done")[-1] or "rec_path" in agent_src.split("Subagent %s FAILED")[-1].split("return")[0] if "Subagent %s FAILED" in agent_src else False, "parent failure block")
check("F2 parent failure names last state", "last_state" in agent_src or "last state" in agent_src.lower().split("subagent %s failed")[ -1][:2000] if "Subagent %s FAILED" in agent_src else False)
check("F3 parent failure keeps recall instruction", "recall the same child" in agent_src)
print("\n%d/%d PASS"%(sum(RESULTS),len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
