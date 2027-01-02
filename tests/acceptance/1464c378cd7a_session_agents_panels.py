#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the Sessions page owns the AGENTS affordances and one reusable panel window.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""1464c378cd7a — the Sessions page owns the AGENTS affordances and one reusable panel window.

Operator, 2026-11-16:
  *"i dont see the tree dot i see on the control panel in the agent session. i want to
    bring the AGENTS panel features into the sessions page left panel (leave as is for
    backup the control panel) … also job panel … the same for org chart and constellation
    … use the already done functions dont replicate codebase."*

Contract:
  A) the Sessions rail header exposes Agents / Jobs / Org / Constellation;
  B) every real team header carries the SAME assign + kebab as the Control AGENTS table,
     while the 8b6ff15dc187 No-team contract is untouched;
  C) the session row menu carries the AGENTS row actions, and the heavy editors/pickers
     are opened in the deck through postMessage (no second form in index.html);
  D) one reusable #panelView iframe hosts exactly one deck panel, scoped to the active
     session; closing it stops the frame;
  E) the deck understands `?panel=`, `longrun-show-panel`, `longrun-scope-session`,
     `longrun-team-action` and `longrun-agent-editor`, and never rewrites the Control
     tab's saved view/filter;
  F) Jobs defaults to the active session, offers an All toggle and reads the in-session
     SJ ledger from the existing route.

Deterministic: static contract on webui/index.html, webui/assets/filtersort.js and
src/longrun/orbit/web/orbit.html. No server, model or network.
Run: python3 tests/acceptance/1464c378cd7a_session_agents_panels.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read_deck(_root):
    """orbit.html plus the extracted assets as one source string...

    Same contract as _read_spa() for index.html (M4): the asset list is parsed
    from orbit.html itself (the /assets/orbit/ <link> stylesheet and the
    ordered module tags), wrapped in <style>/<script> tags so the text mirrors
    the pre-split inline layout."""
    import io as _io
    import re as _re
    with _io.open(os.path.join(_root, "src", "longrun", "orbit", "web", "orbit.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    _refs = _re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html)
    for _rel in _refs:
        if not _rel.startswith("/assets/orbit/"):
            continue
        _p = os.path.join(_root, "webui", _rel.lstrip("/"))
        if os.path.exists(_p):
            with _io.open(_p, encoding="utf-8") as _f:
                _c = _f.read()
            _wrap = "script" if _rel.endswith(".js") else "style"
            _parts.append("<%s>\n%s</%s>" % (_wrap, _c, _wrap))
    return "\n".join(_parts)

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

UI = _read_spa(REPO)
ORBIT = _read_deck(REPO)
FS = open(os.path.join(REPO, "webui", "assets", "filtersort.js"), encoding="utf-8").read()

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# ---- A: rail header entry points ------------------------------------------------
for btn, label in (("railAgents", "agents"), ("railJobs", "jobs"),
                   ("railOrg", "org"), ("railConst", "constellation")):
    tag = UI[UI.find('id="%s"' % btn) - 120:UI.find('id="%s"' % btn) + 700]
    check("A1 %s is a named button" % btn,
          'id="%s"' % btn in UI and 'aria-label="open the %s' % label in tag
          and 'title="open the %s' % label in tag)
check("A2 the four buttons are bound to the one opener",
      '[["railAgents", "agents"], ["railJobs", "jobs"], ["railOrg", "org"], ["railConst", "const"]]'
      in UI and "b.onclick = () => _openDeckPanel(panel)" in UI)

# ---- B: team headers ------------------------------------------------------------
check("B1 assign + new agent are items of the team kebab (no separate icon)",
      'data-a="assign">＋ Assign agents…' in UI
      and 'data-a="newagent">＋ New agent…' in UI
      and 'class="gassign"' not in UI and "openTeamAssign" not in UI)
check("B2 every real team also gets the kebab",
      'g.key === "__none__" ? \'<button class="gkebab"' in UI
      and ': (g.id ? `<button class="gkebab" aria-label="team actions"' in UI)
check("B3 the 8b6ff15dc187 No-team menu/copy/route is still verbatim",
      '"/api/teams/__none__/" + action' in UI
      and all(x in UI for x in ("Reset all sessions…", "Compact all sessions…",
                                "Drop OLD plans…", "Delete ALL sessions…")))
check("B4 a real team's menu offers edit/policy/delete without a second engine",
      'data-a="edit"' in UI and 'data-a="policy"' in UI and 'data-a="del"' in UI
      and '"/api/teams/" + encodeURIComponent(tid) + "/models"' in UI
      and '"/api/teams/" + encodeURIComponent(tid) + "/" + action' in UI)
check("B5 create/automate in the team kebab run the deck's OWN controls",
      'data-a="newjob">＋ New job…' in UI
      and 'data-a="architect">' in UI and '+ SPARK_SVG +' in UI
      and '_dpPostAgentsAction("new-job")' in UI
      and '_dpPostAgentsAction("architect")' in UI
      and 'applyView(_act === "new-job" ? "jobs" : "agents")' in ORBIT
      and 'if (action === "new-job")' in ORBIT)

# ---- C: row menu + delegated editors -------------------------------------------
check("C1 the row menu carries the AGENTS actions",
      all(x in UI for x in ('data-a="prompt"', 'data-a="teams"', 'data-a="reports_to"',
                            'data-a="model"', 'data-a="release"')))
check("C2 every editor is delegated into the deck (no second form here)",
      '_dpPostAgent(s.id, "prompt")' in UI and '_dpPostAgent(s.id, "teams")' in UI
      and '_dpPostAgent(s.id, "reports_to")' in UI and '_dpPostAgent(s.id, "model")' in UI
      and "longrun-agent-editor" in ORBIT and "openTeamPicker" in ORBIT
      and "openAgentEditor" in ORBIT and "openPrompt" in ORBIT)
check("C3 release uses the existing agent DELETE route",
      'api("DELETE", "/api/agents/" + encodeURIComponent(s.id))' in UI)
check("C4 the rail shows the AGENTS row truth (empty ROLE.md + model)",
      'api("GET", "/api/orbit/sessions")' in UI and "_sessMeta" in UI
      and "EMPTY ROLE.md - this agent runs on the bare system prompt" in UI
      and '"model: " + _model' in UI and '"ROLE.md: " + _meta.prompt_chars' in UI)
check("C5 the A-id opens the organigram like the AGENTS table",
      'class="jid" role="button" tabindex="0"' in UI and "_showAgentInOrganigram(s.id)" in UI)
check("C6 right-click opens the SAME menus on sessions and teams",
      "d.oncontextmenu" in UI and "openSessMenu(d, s, ag, e)" in UI
      and "head.oncontextmenu" in UI and "openTeamMenu(head, g, e)" in UI
      and ".sess-menu { position: fixed;" in UI and "max-height: calc(100dvh" in UI)
check("C7 every other object has a right-click too (one dispatcher, no per-widget copies)",
      "function _wireObjectContextMenu()" in UI and 'document.addEventListener("DOMContentLoaded", _wireObjectContextMenu);' in UI
      and "if (e.defaultPrevented) return;" in UI and "function _openCtx(" in UI
      and "Copy this text" in UI)

# ---- D: one reusable window -----------------------------------------------------
check("D1 there is exactly one panel window and one iframe",
      UI.count('id="panelView"') == 1 and UI.count('id="panelFrame"') == 1
      and UI.count('id="controlView"') == 1)
check("D2 the window has the four panel tabs and a named close",
      all('data-panel="%s"' % p in UI for p in ("agents", "jobs", "org", "const"))
      and 'id="pvClose" aria-label="close panel"' in UI)
check("D3 the URL is the deck's own embedded panel, scoped to the session",
      '"/orbit?embed=1&panel=" + encodeURIComponent(panel)' in UI
      and '"&session=" + encodeURIComponent(sid)' in UI)
check("D4 closing stops the deck (about:blank), Escape closes",
      'f.setAttribute("src", "about:blank")' in UI
      and 'e.key === "Escape" && el && !el.hidden' in UI)
check("D5 the full Control tab remains the backup door",
      'if ($("pvControl")) $("pvControl").onclick = () => { _closeDeckPanel(true); showControl(); }' in UI)
check("D6 the window follows the active session",
      '_DP.sid = sessionId; _dpPaint(_DP.panel); _dpSend(_DP.panel, { silent: true });' in UI)
check("D6b a session CHANGE selects its agent box SILENTLY (highlight, no camera)",
      # 2026-12-04 (operator: "selecting sessions doesn't select automatically the agent box
      # in organigram"): once the deck held ANY selection the seed-only message could never
      # move it, so switching sessions left the old box lit. A session change now says so.
      'silent: !!(opts && opts.silent)' in UI
      and 'if (d.silent) app.selectAgentSession(d.session);' in ORBIT
      and "selectAgentSession(sid){" in ORBIT)
check("D6c the selected agent's REPORTING CHAIN lights up (who is the boss)",
      "_paintChain(){" in ORBIT and "this._paintChain();" in ORBIT)
check("D6d every org box NAMES its manager, or states it has none",
      '"\\nno manager — top of its reporting tree"' in ORBIT
      and '"\\nreports to " + a.reports_to' in ORBIT)
check("D6e the chain has its own quieter accent (never a second .sel)",
      ".orgcanvas .node.chain{box-shadow:inset 0 0 0 1px var(--acc2)}" in ORBIT)
check("D7 the constellation/org/job bridges now target #panelFrame",
      'const f = document.getElementById("panelFrame");' in UI
      and "_ensureDeckPanel(\"const\")" in UI and "_ensureDeckPanel(\"org\")" in UI
      and "_ensureDeckPanel(\"jobs\")" in UI
      and 'postMessage({ type: "longrun-focus-node", id: id, session: sid }' in UI)

# ---- E: the deck guest mode -----------------------------------------------------
check("E1 the deck marks itself as an embedded panel from ?panel=",
      'if(/[?&]panel=/.test(location.search))document.documentElement.classList.add("embed-panel")' in ORBIT
      and "html.embed-panel #deckRail" in ORBIT)
check("E2 the deck opens on the requested panel, not the Control tab's view",
      "this.embedPanel" in ORBIT and "this.applyView(this.embedPanel || saved" in ORBIT)
check("E3 a guest frame never rewrites the Control view/filter",
      "if (!this.embedPanel) try { localStorage.setItem(\"orbit_view_v1\", view); }" in ORBIT
      and "if (this.embedPanel) return;" in ORBIT
      and "noPersist: !!this.embedPanel" in ORBIT
      and "if (persist === false) return;" in FS)
check("E4 the new message bridge exists",
      'd.type === "longrun-show-panel"' in ORBIT
      and 'd.type === "longrun-scope-session"' in ORBIT
      and 'd.type === "longrun-team-action"' in ORBIT
      and 'd.type === "longrun-agent-editor"' in ORBIT)
check("E5 the team/agent actions route into the deck's own editors",
      "app.agents.openTeamEdit(ev, tid)" in ORBIT
      and "app.agents.openAssignPicker(ev, tid)" in ORBIT
      and "app.agents.openAgentEditor(ev, a, kind)" in ORBIT
      and "app.agents.openPrompt(a)" in ORBIT)

# ---- F: session-scoped Jobs ----------------------------------------------------
check("F1 Jobs has the session/all scope control",
      'id="jobScopeTools"' in ORBIT and 'id="jobScope"' in ORBIT
      and 'this.scope === "session"' in ORBIT
      and 'this.scope = v === "all" ? "all" : "session"' in ORBIT)
check("F2 the deck reads the existing in-session SJ ledger",
      '"/api/sessions/" + encodeURIComponent(this.scopeSession) + "/sj"' in ORBIT
      and "In-chat subagents" in ORBIT and 'data-sj="' in ORBIT)
check("F3 the session slice uses the agent's jobs and keeps a settled toggle",
      "j.agents || []).includes(this.scopeAgent)" in ORBIT
      and "else if (changed) this.scope = \"session\";" in ORBIT)
check("F4 a job outside the slice widens to ALL before focusing",
      'if (!rec && this.scope === "session")' in ORBIT and "this.scope = \"all\";" in ORBIT)
# 2026-11-18 (operator: "the chat session jobs number is not synced in the job panel"):
# the header counted only RUNNING and TOTAL (a live BLOCKED job was invisible) and left
# the in-session ledger out although its rows are listed right below. The FIRST fix
# hardcoded three states, so A54's round 103 found a session of 7 `error` + 16 `done`
# still printing "0 running / 23" above them: F5 is behavioural — the shipped block is
# executed on fixtures under node — and pins that no state list is hardcoded.
check("F5 the header counts EVERY state present, never a hardcoded list",
      "_countText(rows)" in ORBIT
      and '["running", "blocked", "pending"].filter(s => _n(s))' not in ORBIT
      and "this._countText(this.jobs)" in ORBIT
      and "this._countText(this.jobs.concat(_sjJobs))" not in ORBIT)

_C5 = ""
_i5 = ORBIT.find("  _countText(rows){")
if _i5 >= 0:
    _j5 = ORBIT.find("\n  }", _i5)
    if _j5 > 0:
        _C5 = ORBIT[_i5:_j5 + 4]
if not _C5:
    check("F5b the count block is present and delimited", False, "markers missing")
elif not shutil.which("node"):
    print("SKIP the count block was not executed (node not installed)")
else:
    _harness = r"""
const view = {
__BLOCK__
};
const t = (name, rows) => console.log(name + "\t" + view._countText(rows));
t("A", [{status:"running"},{status:"blocked"},{status:"error"},{status:"partial"},
        {status:"done"},{status:"done"}]);
t("B", [{status:"done"},{status:"done"}]);
t("C", []);
t("D", [{status:"error"},{status:"error"},{status:"done"}]);   // A54's live shape
""".replace("__BLOCK__", _C5)
    _js = os.path.join(tempfile.gettempdir(), "v1044_count_text.js")
    with open(_js, "w", encoding="utf-8") as _fh:
        _fh.write(_harness)
    _run = subprocess.run(["node", _js], capture_output=True, text=True, timeout=60)
    _lines = [ln.split("\t") for ln in _run.stdout.strip().splitlines() if "\t" in ln]
    _got = dict(_lines)
    check("F5c every state present is counted, done last",
          _got.get("A") == "1 running \u00b7 1 blocked \u00b7 1 partial \u00b7 1 error \u00b7 2 done / 6",
          _got.get("A") or _run.stderr[-200:])
    check("F5d a session with no running job does not pretend one is running",
          _got.get("B") == "2 done / 2" and _got.get("D") == "2 error \u00b7 1 done / 3",
          (_got.get("B"), _got.get("D")))
    check("F5e an empty panel still shows a dash", _got.get("C") == "\u2014", _got.get("C"))
check("F6 the in-chat section is labelled and never merged into team jobs",
      "In-chat subagents" in ORBIT and "not dispatched \u00b7 read-only" in ORBIT
      and "no in-chat subagent batch in this session" in ORBIT
      and "In-session jobs" not in ORBIT)
check("F7 a finished job no longer wears a `blocked by` chip",
      '["pending", "queued", "blocked"].indexOf(j.status) >= 0' in ORBIT)

print("---")
passed = sum(results)
print("1464c378cd7a: %d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
