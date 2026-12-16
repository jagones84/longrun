#!/usr/bin/env python3
"""0fceb58d0ffc - team/agent create hotload runtime proof + commit contextmenu e2e.

The goal verifier could not accept code-path reasoning alone, so this test drives
the REAL route handlers in an isolated data dir and executes the REAL contextmenu
handler extracted from the trunk 20-git.js.

  A  RUNTIME team create: POST /api/teams -> registry + teams.updated + GET lists
     it + empty team has 0 members + duplicate refused
  B  RUNTIME agent create: session + agent record + session.created/agent.updated
  C  the WebUI feed wires both event kinds to loadSessions()+loadAgents()
  D  ARCHITECT parity: _team_create / _agent_create on the SAME registry
  E  E2E commit contextmenu: real handler builds 10 items, selection painted once

Deterministic: isolated temp data dir, no model, no network, no server.
Run: python3 tests/acceptance/0fceb58d0ffc_team_and_agent_create_hotload_runtime_proof_and_commit_contextmenu_e2e.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="goal-rt-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
os.environ["LONGRUN_TEAMS_FILE"] = os.path.join(TMP, "teams.json")
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(TMP, "jobs.json")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_GRAPH_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server                       # noqa: E402
from longrun.core import httpapi                      # noqa: E402
from longrun.agent import agents                      # noqa: E402
from longrun.memory import stores                     # noqa: E402
from longrun.orchestrate import orchestration, teams  # noqa: E402

EVENTS = []
_orig = server.publish


def _spy(kind, **kw):
    EVENTS.append({"kind": kind})
    return _orig(kind, **kw)


server.publish = _spy
try:
    from longrun.core import events as ev_mod
    ev_mod.publish = _spy
except Exception:
    pass
for _m in (stores, agents):
    if hasattr(_m, "publish"):
        _m.publish = _spy

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)[:200]) if detail else ""))


class FakeHandler:
    def __init__(self):
        self.sent = None

    def _send(self, code, obj, ctype=None):
        self.sent = {"code": code, "obj": obj}


# --- A. create a TEAM through the real POST /api/teams route -----------------
h = FakeHandler()
orchestration.handle(h, "POST", "/api/teams", {},
                     json.dumps({"name": "amano", "description": "runtime proof"}).encode())
code = (h.sent or {}).get("code")
obj = (h.sent or {}).get("obj") or {}
tid = ((obj.get("team") or {}).get("id")) or ""
check("A1 POST /api/teams -> 200 with a team id",
      code == 200 and obj.get("ok") and tid.startswith("T"), obj)
check("A2 the new team is IN the registry the rail reads",
      any(t["id"] == tid for t in teams.REGISTRY.list()["teams"]))
check("A3 a teams.updated event was published on create",
      any(e["kind"] == "teams.updated" for e in EVENTS), EVENTS[-3:])
h2 = FakeHandler()
orchestration.handle(h2, "GET", "/api/teams", {}, b"")
names = [t.get("name") for t in (((h2.sent or {}).get("obj") or {}).get("teams") or [])]
check("A4 GET /api/teams (the loadAgents refresh) lists amano", "amano" in names, names)
check("A5 the fresh team has 0 members (the case that rendered nothing)",
      (obj.get("team") or {}).get("members") == [], obj.get("team"))
h3 = FakeHandler()
orchestration.handle(h3, "POST", "/api/teams", {}, json.dumps({"name": "amano"}).encode())
check("A6 recreating the same name is refused (already in use)",
      "already in use" in json.dumps((h3.sent or {}).get("obj") or {}))

# --- B. create an AGENT/session through the real store path ------------------
EVENTS.clear()
sess = stores.get_or_create_session(None, "rt agent", None)
check("B1 a new session (= agent) is created", bool(sess and sess.get("id")))
found = [a for a in agents.REGISTRY.list().get("agents", []) if a.get("session") == sess["id"]]
check("B2 an agent record exists for the new session (the rail's agent row)", bool(found))
kinds = [e["kind"] for e in EVENTS]
check("B3 session.created published on create", "session.created" in kinds, kinds)
check("B4 agent.updated published (the WebUI agent refresh signal)", "agent.updated" in kinds, kinds)

# --- C. the WebUI feed wires both event kinds to a refresh -------------------
with open(os.path.join(REPO, "webui/assets/app/15-feed.js"), encoding="utf-8") as f:
    feed = f.read()
check("C1 feed wires teams.updated -> loadSessions()+loadAgents()",
      '"teams.updated": () => { loadSessions(); loadAgents(); }' in feed)
check("C2 feed wires agent.updated -> loadSessions()+loadAgents()",
      '"agent.updated": () => { loadSessions(); loadAgents(); }' in feed)
check("C3 both kinds are subscribed on the SSE stream",
      '"agent.updated"' in feed and '"teams.updated"' in feed)

# --- D. the ARCHITECT path uses the SAME writer ------------------------------
EVENTS.clear()
from longrun.agent import architect as _arch  # noqa: E402
res = _arch._team_create({"name": "arch-team", "description": "architect parity"})
check("D1 architect team.create succeeds", bool(res.get("ok")), res)
atid = ((res.get("team") or {}).get("id")) or ""
check("D2 the architect team is the SAME registry (visible to GET /api/teams)",
      any(t["id"] == atid for t in teams.REGISTRY.list()["teams"]), atid)
check("D3 the architect create published teams.updated too",
      any(e["kind"] == "teams.updated" for e in EVENTS), [e["kind"] for e in EVENTS])
EVENTS.clear()
ares = _arch._agent_create({"name": "arch-agent"})
check("D4 architect agent.create succeeds", bool(ares.get("ok")))
akinds = [e["kind"] for e in EVENTS]
check("D5 architect agent create publishes a refresh event",
      bool(set(akinds) & {"agent.updated", "session.created", "session.updated"}), akinds)

# --- E. E2E: execute the REAL commit contextmenu handler --------------------
with open(os.path.join(REPO, "webui/assets/app/20-git.js"), encoding="utf-8") as f:
    js = f.read()
s = js.index('row.addEventListener("contextmenu", ev => {')
e = js.index("\n    });\n", s) + len("\n    });\n")
handler = js[s:e]
check("E1 the contextmenu handler is found in 20-git.js", len(handler) > 500, len(handler))

JS_TEMPLATE = ['const calls = { openCtx: null, rendered: 0, defer: [] };', "const GIT_STATE = { msel: [], mAnchor: '', open: {}, status: { branch: 'main' } };", 'function _gitMselHas(s){ return GIT_STATE.msel.indexOf(s) >= 0; }', 'function _gitMsel(){ return GIT_STATE.msel; }', "function _gitGroup(){ return { st: { branch: 'main' } }; }", 'function _gitRender(){ calls.rendered++; }', 'function _openCtx(x,y,head,items){ calls.openCtx = {x,y,head,items}; }', 'function gitReviewSelection(){} function gitCopySelection(){}', 'function gitCreateTag(){} function gitCreateBranchAt(){} function gitForkBranch(){}', 'function gitCherryPick(){} function gitRevert(){} function gitResetMenu(){}', 'function _gitMselClear(){}', 'const setTimeout = (fn, ms) => { calls.defer.push(ms); fn(); };', 'const localStorage = { setItem(){} };', "const row = { dataset: { sha: 'abc1234' }, addEventListener(ev, fn){ row[ev] = fn; } };", "const sha = 'abcdef1234567890'; const repo = '/repo';", 'const p = { querySelector(){ return { scrollIntoView(){} }; } };', '__HANDLER__', 'let prevented = 0, stopped = 0;', 'row.contextmenu({ preventDefault(){ prevented++; }, stopPropagation(){ stopped++; }, clientX: 40, clientY: 50 });', 'console.log(JSON.stringify({ prevented, stopped, head: calls.openCtx && calls.openCtx.head,', '  nItems: calls.openCtx ? calls.openCtx.items.length : -1,', '  labels: calls.openCtx ? calls.openCtx.items.map(i => i.label) : [],', '  rendered: calls.rendered, deferred: calls.defer }));']

if shutil.which("node") and handler:
    node_src = "\n".join(JS_TEMPLATE).replace("__HANDLER__", handler)
    tmp = tempfile.mkdtemp(prefix="menu-e2e-")
    mjs = os.path.join(tmp, "menu_e2e.js")
    with open(mjs, "w", encoding="utf-8") as f:
        f.write(node_src)
    pr = subprocess.run(["node", mjs], capture_output=True, text=True, timeout=60)
    out = {}
    try:
        out = json.loads((pr.stdout or "{}").strip().splitlines()[-1])
    except Exception:
        out = {}
    check("E2 the handler prevents the native menu and stops propagation",
          out.get("prevented") == 1 and out.get("stopped") == 1, out)
    check("E3 the menu carries the 10 commit actions",
          out.get("nItems") == 10, out.get("labels"))
    labels = out.get("labels") or []
    wanted = ("Review", "View findings", "Copy commit id", "Create a tag", "Create a branch",
              "Fork", "Cherry-pick", "Revert", "Reset", "Clear selection")
    check("E4 the labels name the real backend actions",
          all(any(k in lab for lab in labels) for k in wanted), labels)
    check("E5 the selection is repainted exactly once, deferred",
          out.get("rendered") == 1 and out.get("deferred") == [0], out)
else:
    print("SKIP E2-E5: node is not installed")

print("---")
print("hotload_runtime_proof: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
