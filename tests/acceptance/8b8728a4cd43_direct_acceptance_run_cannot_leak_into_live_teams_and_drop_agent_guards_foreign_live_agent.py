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
# NOTE: registry_file resolves at import — env must be set before importing longrun.
with open(os.path.join(LIVE,"data","teams.json"),"w") as _fh:
    json.dump({"seq":6,"teams":{"T6":{"id":"T6","n":6,"name":"Evolve","members":["A2","A25"]}}},_fh)
with open(os.path.join(LIVE,"data","agents.json"),"w") as _fh:
    json.dump({"seq":25,"agents":{"real-session":{"id":"A2","n":2,"session":"real-session","kind":"team"}}},_fh)

DRIVER=r'''
import json,os,sys
sys.path.insert(0, os.environ["J64_SRC"])
# simulate an affected acceptance test: only AGENTS_FILE redirected
os.environ["LONGRUN_AGENTS_FILE"]=os.path.join(os.environ["J64_TMP"],"temp-agents.json")
os.environ["LONGRUN_DATA_HOME"]=os.environ["J64_LIVE"]
# seed temp registry so the synthetic session collides as A2 (non-vacuous)
with open(os.environ["LONGRUN_AGENTS_FILE"],"w") as _f:
    json.dump({"seq":1,"agents":{"architect":{"id":"A1","n":1,"session":"architect","kind":"session"}}},_f)
from longrun.agent import agents as A
from longrun.orchestrate import teams as T
a=A.REGISTRY.designate("synthetic-session",name="Synthetic",role="specialist")["agent"]
print("synthetic id:",a["id"])
print("release result:",A.REGISTRY.release("synthetic-session"))
print("teams file:",T.TEAMS_FILE)
'''
driver=os.path.join(TMP,"driver.py")
with open(driver,"w") as _fh: _fh.write(DRIVER)
env=dict(os.environ); env.update({"J64_SRC":os.path.join(REPO,"src"),"J64_TMP":TMP,"J64_LIVE":LIVE,"PYTHONPATH":os.path.join(REPO,"src")})
for k in list(env):
    if k.startswith("LONGRUN_") and k not in ("J64_LIVE",): env.pop(k,None)
env["LONGRUN_DATA_HOME"]=LIVE
p=subprocess.run([sys.executable,driver],env=env,capture_output=True,text=True,timeout=120)
print(p.stdout); print(p.stderr[-2000:] if p.stderr else "")
with open(os.path.join(LIVE,"data","teams.json")) as _fh: teams=json.load(_fh)
members=(teams["teams"]["T6"]["members"] if "T6" in teams.get("teams",{}) else [])
check("A1 direct run does not strip foreign A2 from live T6", "A2" in members, members)
check("A2 driver ran clean", p.returncode==0, p.returncode)
check("A3 synthetic id really collided as A2", "synthetic id: A2" in p.stdout, p.stdout[-300:])
check("A4 TEAMS_FILE co-located in temp dir", os.path.join(TMP,"teams.json") in p.stdout, p.stdout[-300:])
with open(os.path.join(LIVE,"data","agents.json")) as _fh: _live_agents=json.load(_fh)
check("A5 live agents.json unchanged", _live_agents["agents"]["real-session"]["id"]=="A2")

# B: defensive guard in-process (temp registries) — aligned with A: DATA_HOME
TMP2=tempfile.mkdtemp(prefix="j64b-")
os.environ["LONGRUN_DATA_HOME"]=TMP2; os.environ["LONGRUN_CONFIG_DIR"]=os.path.join(TMP2,"cfg")
os.environ["LONGRUN_AGENTS_FILE"]=os.path.join(TMP2,"agents.json"); os.environ["LONGRUN_TEAMS_FILE"]=os.path.join(TMP2,"teams.json")
if os.path.join(REPO,"src") not in sys.path: sys.path.insert(0,os.path.join(REPO,"src"))
from longrun.agent import agents as A2mod
from longrun.orchestrate import teams as T2mod
real=A2mod.REGISTRY.designate("real2",name="Real Two",role="specialist")["agent"]
T2mod.REGISTRY.create("Evolve"); tid=T2mod.REGISTRY.list()["teams"][0]["id"]
T2mod.REGISTRY.add_member(tid, real["id"])
# drop_agent with a foreign session context must not strip the live agent
res=T2mod.REGISTRY.drop_agent(real["id"], session_id="some-other-session")
check("B1 drop_agent refuses foreign live id", res.get("ok") is False and real["id"] in T2mod.REGISTRY.members_of(tid), (res,T2mod.REGISTRY.members_of(tid)))
# session_id=None must NOT bypass the guard (fail-closed)
res_none=T2mod.REGISTRY.drop_agent(real["id"])
check("B1b session_id=None still refused", res_none.get("ok") is False and real["id"] in T2mod.REGISTRY.members_of(tid), (res_none,T2mod.REGISTRY.members_of(tid)))
# legitimate release path still strips (own session) and reports it
_rel=A2mod.REGISTRY.release("real2")
check("B2 own release still strips membership", real["id"] not in T2mod.REGISTRY.members_of(tid), T2mod.REGISTRY.members_of(tid))
check("B2b release reports team_strip ok", _rel.get("team_strip")=="ok" and _rel.get("ok") is True, _rel)
# C: cross-registry live-file branch — this process's teams file IS live,
# but its agents registry is temp; a foreign live A2 must block the strip.
import json as _json2
_live_dir=os.path.join(TMP2,"livehome"); os.makedirs(os.path.join(_live_dir,"data"),exist_ok=True)
with open(os.path.join(_live_dir,"data","agents.json"),"w") as _fh:
    _json2.dump({"seq":2,"agents":{"live-sess":{"id":"A9","session":"live-sess","kind":"team"}}},_fh)
with open(os.path.join(_live_dir,"data","teams.json"),"w") as _fh:
    _json2.dump({"seq":1,"teams":{"T9":{"id":"T9","n":9,"name":"Live","members":["A9"]}}},_fh)
_orig_teams_file=T2mod.TEAMS_FILE
_orig_data_dir=T2mod.paths.DATA_DIR
T2mod.TEAMS_FILE=os.path.join(_live_dir,"data","teams.json")
T2mod.paths.DATA_DIR=os.path.join(_live_dir,"data")
try:
    _res_c=T2mod.REGISTRY.drop_agent("A9", session_id="temp-sess")
finally:
    T2mod.TEAMS_FILE=_orig_teams_file
    T2mod.paths.DATA_DIR=_orig_data_dir
check("C1 live-file branch refuses foreign A9", _res_c.get("ok") is False, _res_c)
print("\n%d/%d checks passed"%(len(CHECKS)-len(FAILED),len(CHECKS)))
if FAILED: print("FAILED: "+", ".join(FAILED)); sys.exit(1)
