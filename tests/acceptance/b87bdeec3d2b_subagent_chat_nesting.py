#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (a subagent's activity is NESTED in the chat, and the TODO strip is compact.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""b87bdeec3d2b — a subagent's activity is NESTED in the chat, and the TODO strip is compact.

Operator (2026-12-06, TRAE screenshots): *"in chat sessions the agents behave like that
… the webui in chats show like that with subsequential nested collapsible menus
delivering information on what the subagent is doing … can it be applied to also
longrun please? … see also the todo over msg box that contains the checks only icons
very useful to save spaces."*

The gap was exact: a child run published `tool.call`/`agent.thought` with only
`run=<child>` and NO session, so `_dispatchTurnEvent` dropped every frame and the
parent saw one flat "Subagent" row. The fix, pinned here:

  * `subagent.spawn(..., subagent_id=...)` accepts the id the PARENT generated, so the
    parent's `tool.call` card already names the child it is about to start;
  * every child frame is tagged with `subagent_id` + `parent_run_id`, and the chat path
    hands `spawn` the parent emitter, so the frames also carry `session`/`turn_id`;
  * `subagent.start`/`subagent.done` now travel through that emitter too;
  * the parent `tool.call` carries `subagent_id`, the result carries `subagent_id` +
    `run_id` (the latter lets a reload fetch the child trace);
  * the WebUI renders the child's prose and tool activity UNDER its card, grouped as
    "Read N files · Searched … · Ran …" collapsible lines; a nested subagent recurses;
  * a refresh can rebuild the child activity from `/api/agent/runs/<run_id>`;
  * the composer gains ONE compact TODO strip: "N/M tasks completed", icons, the current
    task, a dropup list, a row that jumps to the chat block, and no duplicate count in
    the old status label.

Deterministic: the child run is stubbed; no network.
Run: python3 tests/acceptance/b87bdeec3d2b_subagent_chat_nesting.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def _read_spa(_root):
    """index.html plus the extracted assets as one source string...

    The asset list is parsed from index.html itself (the <link> stylesheet and
    the ordered /assets/app/*.js module tags), wrapped in <style>/<script> tags
    so the text mirrors the pre-split inline layout."""
    import io as _io
    import re as _re
    with _io.open(os.path.join(_root, "webui", "index.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    _refs = _re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html)
    for _rel in _refs:
        if not (_rel.endswith(".css") or "/assets/app/" in _rel):
            continue
        _p = os.path.join(_root, "webui", _rel.lstrip("/"))
        if os.path.exists(_p):
            with _io.open(_p, encoding="utf-8") as _f:
                _c = _f.read()
            _wrap = "script" if _rel.endswith(".js") else "style"
            _parts.append("<%s>\n%s</%s>" % (_wrap, _c, _wrap))
    return "\n".join(_parts)


def _spa_tmp(_root):
    """_read_spa() materialised as a temp file, for helpers that take a path."""
    import tempfile as _tf
    _fd, _p = _tf.mkstemp(suffix=".html")
    with os.fdopen(_fd, "w", encoding="utf-8") as _f:
        _f.write(_read_spa(_root))
    return _p

TMP = tempfile.mkdtemp(prefix="sf-v1676-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DB"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR"):
    os.makedirs(os.environ["LONGRUN_" + _k], exist_ok=True)
os.makedirs(os.environ["LONGRUN_DATA_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import subagent as S            # noqa: E402

UI = _read_spa(REPO)
AGENT_SRC = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
                 encoding="utf-8").read()
HTTP_SRC = open(os.path.join(REPO, "src", "longrun", "core", "httpapi.py"),
                encoding="utf-8").read()
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


# --- 1. the child frames carry the parent's identity -----------------------
def fake_child(goal, max_steps=6, model=None, on_event=None, script=None, run_id=None,
               workspace=None, fallbacks=None, token_budget=None, session=None,
               acceptance=None, usd_budget=None, seed_history=None):
    on_event("tool.call", run=run_id, tool="fs.read", args={"path": "repogit.py"})
    on_event("tool.result", run=run_id, tool="fs.read", ok=True, stdout="x")
    on_event("agent.thought", run=run_id, i=1, thought="read the review engine")
    on_event("agent.finish", run=run_id, summary="mapped it")
    return {"ok": True, "status": "done", "summary": "mapped",
            "trace": [{"i": 1, "thought": "read", "tool": "fs.read",
                       "args": {"path": "repogit.py"}}]}


seen = []


def parent_emit(kind, **d):
    # the real chat `_emit` stamps these; the test mirrors the same contract
    d.setdefault("session", "sess1")
    d.setdefault("turn_id", "turn1")
    seen.append((kind, d))


S.api_v02.agent_run_v2 = fake_child
SID = "sub_fixed0001"
sp = S.spawn("map the review", parent_run_id="parent1", max_steps=3,
             on_event=parent_emit, depth=0, session="sess1",
             parent_allow=None, subagent_id=SID)
check("spawn: the PARENT-provided id is used (the card exists before the child)",
      sp.get("subagent_id") == SID, str(sp))
check("spawn: the child run id is returned for a reload trace",
      bool(sp.get("run_id")), str(sp.get("run_id")))
res = S.collect(SID, timeout=5) or {}
check("spawn: the stubbed child completes", res.get("ok") is True, str(res)[:120])
kinds = [k for k, _ in seen]
for kind in ("subagent.start", "tool.call", "tool.result", "agent.thought",
             "agent.finish", "subagent.done"):
    check("frames: %s reaches the parent emitter" % kind, kind in kinds, str(kinds))
check("frames: every child frame names its subagent_id",
      all(d.get("subagent_id") == SID for _, d in seen),
      str([(k, d.get("subagent_id")) for k, d in seen]))
check("frames: every child frame names its parent run",
      all(d.get("parent_run_id") == "parent1" for _, d in seen),
      str([(k, d.get("parent_run_id")) for k, d in seen]))
check("frames: the chat emitter's session/turn survive on every frame",
      all(d.get("session") == "sess1" and d.get("turn_id") == "turn1"
          for _, d in seen), str([(k, d.get("session")) for k, d in seen]))
check("id: a fresh id has the sub_ prefix",
      S.new_id().startswith("sub_") and len(S.new_id()) == 14, S.new_id())


# --- 2. the parent path links the card to the child ------------------------
check("agent: the chat path creates the id BEFORE the tool.call",
      AGENT_SRC.index("sid = recall or _sub.new_id()") < AGENT_SRC.index('on_event("tool.call", session=sess["id"], tool="subagent"'))
check("agent: the call args name the child (nested UI anchor)",
      '"subagent_id": sid}' in AGENT_SRC or '"subagent_id": sid,' in AGENT_SRC)
check("agent: spawn receives the same emitter (child frames reach the transcript)",
      "on_event=on_event" in AGENT_SRC and "subagent_id=sid" in AGENT_SRC)
check("agent: the result persists subagent_id + run_id",
      '"subagent_id": sid, "run_id": rid' in AGENT_SRC)
check("attach: a refreshed turn replays the child's prose/lifecycle frames",
      all(k in HTTP_SRC for k in ('"agent.thought"', '"agent.finish"',
                                  '"subagent.start"', '"subagent.done"')))


# --- 3. the nested transcript in the WebUI ---------------------------------
check("ui: a child state registry and the card→child bind exist",
      "const SUB_STATE" in UI and "function _subBind(" in UI
      and "function _subEnsure(" in UI)
check("ui: child tool calls/results nest under the spawning card",
      "function _subCall(" in UI and "function _subResult(" in UI
      and "function _isChildFrame(" in UI
      and "if (_isChildFrame(d)) { _subCall(d); return; }" in UI)
check("ui: child prose (agent.thought/agent.finish) renders in the block",
      "function _subProse(" in UI and 'es.addEventListener("agent.thought"' in UI
      and 'es.addEventListener("agent.finish"' in UI)
check("ui: child lifecycle drives the status chip",
      'es.addEventListener("subagent.start"' in UI
      and 'es.addEventListener("subagent.done"' in UI
      and "function _subStatus(" in UI and "function _subDone(" in UI)
check("ui: activity is grouped as a collapsible summary line",
      "function _subGroup(" in UI and '"subgroup-t"' in UI
      and "function _subBump(" in UI and "Read \" + n + \" file" in UI
      and "Searched files" in UI and "Ran \" + n + \" command" in UI)
check("ui: a nested subagent recurses (its own card holds its own frames)",
      "function _subTrace(" in UI and 'tool === "subagent"' in UI
      and "args.subagent_id" in UI)
check("ui: a refresh can reload the child trace from its run id",
      '"/api/agent/runs/"' in UI and "function _subTrace(" in UI)
check("ui: a result keeps the CALL's args (the file name never becomes a bare verb)",
      "d._toolArgs = args" in UI and "card._toolArgs" in UI)
check("ui: the subagent card opens itself (live) and carries a status chip",
      'card.classList.add("subagent")' in UI and "if (expand) card.classList.add(\"expanded\")" in UI
      and "tc-substat" in UI)
check("css: nested rails, groups and prose share the one anatomy",
      ".subagent-kids {" in UI and ".subgroup > summary {" in UI
      # 2026-12-13 (operator: one thread style): the child prose rides the SAME
      # details.think row as the main chat — the duplicate .subprose rules died
      # with the duplicate markup; only the obs/done label tone is nested-only.
      and "details.think.obs > summary" in UI
      and "details.think.done > summary" in UI
      and ".subprose {" not in UI and ".tc-substat.live" in UI)


# --- 4. the compact TODO list, opened by the strip's ONE tasks icon ---------
# 2026-12-06 (operator: *"se clicchi quei quattro trattini lì deve apparire la nuova
# modalità compatta dei Task … non mi puoi duplicare le icone"*): the separate #todoBar
# row is GONE. The strip's left tasks icon (data-cs="plan") is the only trigger and it
# renders the list into #csBody; the RH sidebar Plan panel is untouched.
check("todo: one trigger only — the strip's tasks icon, no second bar",
      'data-cs="plan"' in UI and 'id="todoBar"' not in UI
      and 'id="todoBarToggle"' not in UI and 'id="todoBarList"' not in UI
      and 'id="todoBarCur"' not in UI)
check("todo: that icon renders the compact list into the strip's own panel",
      'if (key === "plan") {' in UI and 'renderTaskList($("csBody"))' in UI
      and "function renderTaskList(" in UI)
check("todo: the pane names the task in progress (the count stays in the strip label)",
      "tasks Completed" in UI and 'head.textContent = cur ? "now: "' in UI
      and "function _taskGo(" in UI and "details.tctree[data-id=" in UI)
check("todo: the done/total count has ONE home (the strip's label, no todoOwns switch)",
      "todoOwns" not in UI and "_taskStatusText(true)" in UI
      and "_taskStatusText(false)" in UI)
check("css: the compact rows and the status glyphs exist, the old bar CSS is gone",
      ".tb-head {" in UI and ".tb-row {" in UI and "#todoBar {" not in UI
      and ".tb-row.done .tb-st" in UI and ".tb-row.doing .tb-st" in UI)
check("todo: it follows the SAME graph the Plan panel renders",
      "function renderTaskList(" in UI and "planNodes(graph)" in UI
      and 'if (_csIsOpen("plan")) renderTaskList($("csBody"));' in UI)


# --- 5. the inline script still parses --------------------------------------
if shutil.which("node"):
    js = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8");
const parts = [];
let i = 0;
while (true) {
  const s = src.indexOf("<script", i);
  if (s < 0) break;
  const e = src.indexOf(">", s);
  if (e < 0) break;
  const c = src.indexOf("</script>", e);
  if (c < 0) break;
  if (src.slice(s, e + 1).indexOf("src=") < 0) parts.push(src.slice(e + 1, c));
  i = c + 9;
}
if (!parts.length) { console.log("no inline script"); process.exit(1); }
parts.forEach(p => new Function(p.replace(/^import[^\n]*$/gm, "").replace(/^export\s*\{[^}]*\};?\s*$/gm, "")));
console.log("parsed");
"""
    jf = os.path.join(TMP, "parse.js")
    with open(jf, "w", encoding="utf-8") as f:
        f.write(js)
    p = subprocess.run(["node", jf, _spa_tmp(REPO)],
                       capture_output=True, text=True, timeout=60)
    check("js: the inline script parses", p.stdout.strip() == "parsed",
          (p.stderr or p.stdout)[:200])
else:
    print("SKIP js: node is not installed")

failed = [i for i, ok in enumerate(results) if not ok]
print("\n%d/%d checks passed" % (len(results) - len(failed), len(results)))
sys.exit(1 if failed else 0)
