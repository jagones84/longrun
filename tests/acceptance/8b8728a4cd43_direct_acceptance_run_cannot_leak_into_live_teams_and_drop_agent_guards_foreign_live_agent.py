#!/usr/bin/env python3
"""8b8728a4cd43 — a DIRECT acceptance run cannot leak into live teams.json.

Defect (autodebug 20261230-1525): 94/135 files set LONGRUN_AGENTS_FILE but not
LONGRUN_TEAMS_FILE; the home tripwire only arms under battery.sh; a direct
`python3 tests/acceptance/<x>.py` therefore wrote the LIVE teams.json, and a
temp-registry release() of a colliding id (A2) stripped the real A2 from T6.

Door chosen: centralise the env isolation in `longrun.util.paths` — every
registry file default derives from the ONE data-dir home, so redirecting
LONGRUN_AGENTS_FILE (or DATA_DIR) co-locates the sibling registries. No
per-file lines, no test logic in src/. Plus the defensive guard: drop_agent
must not strip an id that names a live agent of a DIFFERENT session.

Run: python3 tests/acceptance/8b8728a4cd43_direct_acceptance_run_cannot_leak_into_live_teams_and_drop_agent_guards_foreign_live_agent.py
"""
import json, os, subprocess, sys, tempfile
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FAILED=[]; CHECKS=[]
def check(n,ok,d=""):
    print(("PASS " if ok else "FAIL ")+n+((" — %s"%str(d)) if d else "")); CHECKS.append(n)
    if not ok: FAILED.append(n)

TMP=tempfile.mkdtemp(prefix="j64-")
LIVE=os.path.join(TMP,"live"); os.makedirs(os.path.join(LIVE,"data"))
# fake live home: teams.json with T6 containing A2; agents.json with A2->real session
json.dump({"seq":6,"teams":{"T6":{"id":"T6","n":6,"name":"Evolve","members":["A2","A25"]}}}, open(os.path.join(LIVE,"data","teams.json"),"w"))
json.dump({"seq":25,"agents":{"real-session":{"id":"A2","n":2,"session":"real-session","kind":"team"}}}, open(os.path.join(LIVE,"data","agents.json"),"w"))

DRIVER=r'''
import os,sys
sys.path.insert(0, os.environ["J64_SRC"])
# simulate an affected acceptance test: only AGENTS_FILE redirected
os.environ["LONGRUN_AGENTS_FILE"]=os.path.join(os.environ["J64_TMP"],"temp-agents.json")
os.environ["LONGRUN_DATA_HOME"]=os.environ["J64_LIVE"]
from longrun.agent import agents as A
from longrun.orchestrate import teams as T
a=A.REGISTRY.designate("synthetic-session",name="Synthetic",role="specialist")["agent"]
print("synthetic id:",a["id"])
A.REGISTRY.release("synthetic-session")
print("teams file:",T.TEAMS_FILE)
'''
driver=os.path.join(TMP,"driver.py"); open(driver,"w").write(DRIVER)
env=dict(os.environ); env.update({"J64_SRC":os.path.join(REPO,"src"),"J64_TMP":TMP,"J64_LIVE":LIVE,"PYTHONPATH":os.path.join(REPO,"src")})
for k in list(env):
    if k.startswith("LONGRUN_") and k not in ("J64_LIVE",): env.pop(k,None)
env["LONGRUN_DATA_HOME"]=LIVE
p=subprocess.run([sys.executable,driver],env=env,capture_output=True,text=True,timeout=120)
print(p.stdout); print(p.stderr[-2000:] if p.stderr else "")
teams=json.load(open(os.path.join(LIVE,"data","teams.json")))
members=(teams["teams"]["T6"]["members"] if "T6" in teams.get("teams",{}) else [])
check("A1 direct run does not strip foreign A2 from live T6", "A2" in members, members)
check("A2 driver ran clean", p.returncode==0, p.returncode)

# B: defensive guard in-process (temp registries)
TMP2=tempfile.mkdtemp(prefix="j64b-")
os.environ["LONGRUN_DATA_DIR"]=os.path.join(TMP2,"data"); os.environ["LONGRUN_CONFIG_DIR"]=os.path.join(TMP2,"cfg")
os.environ["LONGRUN_AGENTS_FILE"]=os.path.join(TMP2,"agents.json"); os.environ["LONGRUN_TEAMS_FILE"]=os.path.join(TMP2,"teams.json")
if os.path.join(REPO,"src") not in sys.path: sys.path.insert(0,os.path.join(REPO,"src"))
from longrun.agent import agents as A2mod
from longrun.orchestrate import teams as T2mod
real=A2mod.REGISTRY.designate("real2",name="Real Two",role="specialist")["agent"]
T2mod.REGISTRY.create("Evolve"); tid=T2mod.REGISTRY.list()["teams"][0]["id"]
T2mod.REGISTRY.add_member(tid, real["id"])
# drop_agent with a foreign session context must not strip the live agent
res=T2mod.REGISTRY.drop_agent(real["id"], session_id="some-other-session")
check("B1 drop_agent refuses foreign live id", real["id"] in T2mod.REGISTRY.members_of(tid), (res,T2mod.REGISTRY.members_of(tid)))
# legitimate release path still strips (own session)
A2mod.REGISTRY.release("real2")
check("B2 own release still strips membership", real["id"] not in T2mod.REGISTRY.members_of(tid), T2mod.REGISTRY.members_of(tid))
print("\n%d/%d checks passed"%(len(CHECKS)-len(FAILED),len(CHECKS)))
if FAILED: print("FAILED: "+", ".join(FAILED)); sys.exit(1)
