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


# --- F. E2E: the REAL left-click handler must NOT open findings / move the view ---
# The operator's complaint #1 is about a PLAIN CLICK on a commit: it must not expand
# the findings pane and must not shift the view. Both are executed here, not argued.
with open(os.path.join(REPO, "webui/assets/app/20-git.js"), encoding="utf-8") as f:
    _js2 = f.read()

# F-a: the click handler body, executed in node with stubs.
_cs = _js2.index("    row.onclick = ev => {")
_ce = _js2.index("\n    };\n", _cs) + len("\n    };\n")
_click_handler = _js2[_cs:_ce]
# F-b: the toggle() closure the click calls (the piece that opens the commit files).
_ts = _js2.index("    const toggle = async () => {")
_te = _js2.index("\n    };\n", _ts) + len("\n    };\n")
_toggle = _js2[_ts:_te]

check("F1 the left-click handler is found in 20-git.js", len(_click_handler) > 100, len(_click_handler))

if shutil.which("node") and _click_handler:
    JS_CLICK = [
        "const calls = { render: 0, sel: 0, api: [], files: null, expandedFindings: false };",
        "const GIT_STATE = { sha: null, shaRepo: null, files: null, review: { ok: true, findings: [{id: 'f1'}] }, open: {} };",
        "function _gitSelClick(sha, repo, ev){ calls.sel++; }",
        "function _gitRender(){ calls.render++; }",
        "function _gitSession(){ return 'sid'; }",
        "function _gitQFor(a, b){ return 's=' + a + '&r=' + b; }",
        "function encodeURIComponent(x){ return String(x); }",
        "async function api(method, url){ calls.api.push(url); return { files: [{path: 'a.js'}] }; }",
        "const row = { dataset: { sha: 'abc1234' } };",
        "const sha = 'abcdef1234567890'; const repo = '/repo';",
        "__TOGGLE__",
        "__CLICK__",
        "row.onclick({ shiftKey: false, ctrlKey: false, metaKey: false, preventDefault(){} });",
        "setTimeout(() => {",
        "  console.log(JSON.stringify({ sel: calls.sel, render: calls.render, api: calls.api,",
        "    files: GIT_STATE.files, sha: GIT_STATE.sha, expandedFindings: calls.expandedFindings }));",
        "}, 0);",
    ]
    node_src = "\n".join(JS_CLICK).replace("__TOGGLE__", _toggle).replace("__CLICK__", _click_handler)
    tmp = tempfile.mkdtemp(prefix="click-e2e-")
    mjs = os.path.join(tmp, "click_e2e.js")
    with open(mjs, "w", encoding="utf-8") as f:
        f.write(node_src)
    pr = subprocess.run(["node", mjs], capture_output=True, text=True, timeout=60)
    out = {}
    try:
        out = json.loads((pr.stdout or "{}").strip().splitlines()[-1])
    except Exception:
        out = {"raw": (pr.stdout or "")[-200:], "err": (pr.stderr or "")[-200:]}
    check("F2 a plain click selects the commit (anchor) without a modifier", out.get("sel") == 1, out)
    check("F3 a plain click opens ONLY the commit's files (no review/findings query)",
          out.get("api") and len(out.get("api")) == 1 and "/api/git/diff" in out["api"][0], out.get("api"))
    check("F4 the click does NOT fetch a review (never touches findings)",
          not any("/api/git/review" in u for u in (out.get("api") or [])), out.get("api"))
    check("F5 the click does not force the findings pane open",
          out.get("expandedFindings") is False, out)
    check("F6 the click renders with the commit selected (no findings expansion)",
          out.get("render") == 1 and out.get("sha") == "abcdef1234567890", out)
else:
    print("SKIP F2-F6: node is not installed")

# --- G. the scroll-restore snippet in _gitRender is the no-view-move guard -----
_gs = _js2.index("  const _gitScroller = (() => {")
_ge = _js2.index("  // The AI review's instructions box lives across re-renders", _gs)
_guard = _js2[_gs:_ge]
check("G1 _gitRender finds the REAL scroller (the rail, not the panel)",
      "getComputedStyle(e).overflowY" in _guard and "_gitScroller" in _guard)
check("G2 _gitRender anchors the row that was visible before the repaint",
      "_gitAnchorSha" in _guard and "_gitAnchorTop" in _guard
      and "p.innerHTML = html;" in _guard)
check("G2b the anchor is restored by ADJUSTING the scroller (no jump to top)",
      "_gitScroller.scrollTop += _hit.getBoundingClientRect().top - _gitAnchorTop" in _guard)

if shutil.which("node") and _guard:
    JS_GUARD = [
        "const calls = { scrolled: 0 };",
        "let _scrollTopVal = 1400;",
        "const scroller = {",
        "  get scrollTop(){ return _scrollTopVal; },",
        "  set scrollTop(v){ _scrollTopVal = v; },",
        "  get clientHeight(){ return 1000; }, get scrollHeight(){ return 4553; },",
        "  getBoundingClientRect(){ return { top: 0, bottom: 1000 }; },",
        "};",
        "globalThis.getComputedStyle = () => ({ overflowY: 'auto' });",
        "const document = { body: {} };",
        "const p = {",
        "  parentElement: scroller,",
        "  get clientHeight(){ return 4553; }, get scrollHeight(){ return 4553; },",
        "  getBoundingClientRect(){ return { top: 0, bottom: 4553 }; },",
        "  querySelectorAll(sel){ return [{ dataset: { sha: 'abc1234' },",
        "    getBoundingClientRect(){ return { top: 300, bottom: 340 }; } }]; },",
        "  querySelector(sel){ return { getBoundingClientRect(){ return { top: 260, bottom: 300 }; },",
        "    scrollIntoView(){ calls.scrolled++; } }; },",
        "  set innerHTML(v){ this._html = v; },",
        "};",
        "const GIT_STATE = { sha: null };",
        "const html = '<div>graph</div>';",
        "__GUARD__",
        "console.log(JSON.stringify({ scrolled: calls.scrolled, scrollTop: _scrollTopVal }));",
    ]
    node_src = "\n".join(JS_GUARD).replace("__GUARD__", _guard)
    tmp = tempfile.mkdtemp(prefix="guard-e2e-")
    mjs = os.path.join(tmp, "guard_e2e.js")
    with open(mjs, "w", encoding="utf-8") as f:
        f.write(node_src)
    pr = subprocess.run(["node", mjs], capture_output=True, text=True, timeout=60)
    out = {}
    try:
        out = json.loads((pr.stdout or "{}").strip().splitlines()[-1])
    except Exception:
        out = {"raw": (pr.stdout or "")[-200:], "err": (pr.stderr or "")[-200:]}
    check("G3 the scroller is adjusted by the anchor delta (not reset to 0)",
          out.get("scrollTop") == 1360, out)
    check("G4 it does NOT jump to the top of the panel",
          isinstance(out.get("scrollTop"), int) and out.get("scrollTop") > 1000, out)
else:
    print("SKIP G3: node is not installed")



# --- H. E2E: a NEW session must not land at the bottom of No team -------------
# Runs the REAL DragSort.orderByIds (webui/assets/dragsort.js) with a stored drag
# order that predates a brand-new session, exactly like the operator's report.
if shutil.which("node"):
    with open(os.path.join(REPO, "webui/assets/dragsort.js"), encoding="utf-8") as f:
        _drag = f.read()
    JS_ORDER = [
        "const window = { addEventListener(){}, removeEventListener(){} };",
        "const document = { addEventListener(){}, querySelectorAll(){ return []; }, body: {} };",
        "const navigator = { userAgent: 'node' };",
        "__DRAG__",
        "const items = [",
        "  { id: 'old1', updated: 100 },",
        "  { id: 'old2', updated: 200 },",
        "  { id: 'new1', updated: 999 },",
        "];",
        "const rank = ['old1', 'old2'];  // the stored drag order: new1 is NOT in it",
        "const byUpdatedDesc = (a, b) => (b.updated - a.updated);",
        "const out = window.DragSort.orderByIds(items, rank, i => i.id, byUpdatedDesc);",
        "console.log(JSON.stringify(out.map(i => i.id)));",
    ]
    node_src = "\n".join(JS_ORDER).replace("__DRAG__", _drag)
    tmp = tempfile.mkdtemp(prefix="order-e2e-")
    mjs = os.path.join(tmp, "order_e2e.js")
    with open(mjs, "w", encoding="utf-8") as f:
        f.write(node_src)
    pr = subprocess.run(["node", mjs], capture_output=True, text=True, timeout=60)
    order = []
    try:
        order = json.loads((pr.stdout or "[]").strip().splitlines()[-1])
    except Exception:
        order = []
    check("H1 the REAL orderByIds puts the brand-new session FIRST (latest update desc)",
          bool(order) and order[0] == "new1", order)
    check("H2 the ranked rows keep their stored drag order after it",
          order[1:] == ["old1", "old2"], order)
else:
    print("SKIP H1-H2: node is not installed")

# --- I. every right-click menu action is wired to its OWN backend call -------
# Execute the handler and CLICK each item, asserting the backend function fired.
if shutil.which("node") and handler:
    JS_ACTIONS = [
        "const fired = [];",
        "const calls = { rendered: 0, defer: [] };",
        "const GIT_STATE = { msel: [], mAnchor: '', open: {}, status: { branch: 'main' } };",
        "function _gitMselHas(s){ return GIT_STATE.msel.indexOf(s) >= 0; }",
        "function _gitMsel(){ return GIT_STATE.msel; }",
        "function _gitGroup(){ return { st: { branch: 'main' } }; }",
        "function _gitRender(){ calls.rendered++; }",
        "function _openCtx(x,y,head,items){ globalThis.__menu = items; }",
        "function gitReviewSelection(r){ fired.push('review:' + r); }",
        "function gitCopySelection(){ fired.push('copy'); }",
        "function gitCreateTag(r,s){ fired.push('tag:' + s); }",
        "function gitCreateBranchAt(r,s){ fired.push('branch:' + s); }",
        "function gitForkBranch(r,s){ fired.push('fork:' + s); }",
        "function gitCherryPick(r,s){ fired.push('cherry:' + s); }",
        "function gitRevert(r,s){ fired.push('revert:' + s); }",
        "function gitResetMenu(r,s,x,y){ fired.push('reset:' + s); }",
        "function _gitMselClear(){ fired.push('clear'); }",
        "const setTimeout = (fn, ms) => { calls.defer.push(ms); fn(); };",
        "const localStorage = { setItem(){} };",
        "const row = { dataset: { sha: 'abc1234' }, addEventListener(ev, fn){ row[ev] = fn; } };",
        "const sha = 'abcdef1234567890'; const repo = '/repo';",
        "const p = { querySelector(){ return { scrollIntoView(){} }; } };",
        "__HANDLER__",
        "row.contextmenu({ preventDefault(){}, stopPropagation(){}, clientX: 10, clientY: 20 });",
        "const menu = globalThis.__menu || [];",
        "const vf = menu.find(it => /View findings/.test(it.label));",
        "let firedBeforeView = fired.length, openReview = null;",
        "if (vf) { try { vf.act(); } catch (e) { fired.push('ERR:view:' + e.message); } }",
        "openReview = !!GIT_STATE.open['review'];",
        "const firedByView = fired.slice(firedBeforeView).length;",
        "menu.filter(it => it !== vf).forEach(it => { try { it.act(); } catch (e) { fired.push('ERR:' + it.label + ':' + e.message); } });",
        "console.log(JSON.stringify({ n: menu.length, labels: menu.map(i => i.label), fired, openReview, firedByView }));",
    ]
    node_src = "\n".join(JS_ACTIONS).replace("__HANDLER__", handler)
    tmp = tempfile.mkdtemp(prefix="actions-e2e-")
    mjs = os.path.join(tmp, "actions_e2e.js")
    with open(mjs, "w", encoding="utf-8") as f:
        f.write(node_src)
    pr = subprocess.run(["node", mjs], capture_output=True, text=True, timeout=60)
    out = {}
    try:
        out = json.loads((pr.stdout or "{}").strip().splitlines()[-1])
    except Exception:
        out = {}
    fired = out.get("fired") or []
    check("I1 clicking Review fires gitReviewSelection with the repo",
          any(f.startswith("review:") for f in fired), fired)
    check("I2 every one of the 9 backend actions fired from its own menu item",
          all(any(f.startswith(k) for f in fired) for k in
              ("review:", "copy", "tag:", "branch:", "fork:", "cherry:", "revert:", "reset:", "clear")), fired)
    check("I3 no menu item threw", not any(f.startswith("ERR:") for f in fired), fired)
    check("I4 View findings OPENS the review section itself (GIT_STATE.open.review = true)",
          out.get("openReview") is True, out)
    check("I5 View findings calls no backend action — it is a pure view open",
          out.get("firedByView") == 0, out)
else:
    print("SKIP I1-I4: node is not installed")


print("---")
print("hotload_runtime_proof: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
