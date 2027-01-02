#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract ((RED) — the composer `/` menu is grouped and the doc bar is graphical.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""0cf9589fd46e (RED) — the composer `/` menu is grouped and the doc bar is graphical.

Pins the frontend contract of a81b48468504/daa8986e62f3: the backend catalogue is applied on
boot, the menu renders plugins -> commands -> skills with an icon/hint/key footer,
plugin rows open a member submenu, `/plan` and `/spec` are intercepted before
`/goal`, and the durable plan bar mirrors the goal bar. Deterministic: source
contracts only, no browser, no server, no model.
"""
import os
import sys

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

UI = _read_spa(REPO)
AGENT = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"), encoding="utf-8").read()
SLASH = open(os.path.join(REPO, "src", "longrun", "core", "slash.py"), encoding="utf-8").read()

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


# ------------------------------------------------------------- A: catalogue
check("A1 the frontend keeps only a first-paint FALLBACK (let, replaced on boot)",
      "let SLASH_COMMANDS = [" in UI and "SLASH_COMMANDS = r.commands.map(c => Object.assign({}, c," in UI)
check("A2 the index is rebuilt from ONE function",
      "const SLASH_BY_ID = {};" in UI and "function _indexSlash() {" in UI
      and "Object.keys(SLASH_BY_ID).forEach(k => { delete SLASH_BY_ID[k]; });" in UI)
check("A3 the loader reads the backend route",
      "async function loadSlashCatalog() {" in UI
      and 'api("GET", "/api/slash" + (sessionId ? "?session="' in UI)
check("A4 the loader applies plugins and docs too",
      "_SLASH_PLUGINS = Array.isArray(r.plugins) ? r.plugins : [];" in UI
      and "_DOCS = (r.docs && typeof r.docs === \"object\") ? r.docs : null;" in UI)
check("A5 the fallback carries all six commands",
      all(('id: "%s"' % cid) in UI for cid in ("goal", "plan", "spec", "plugins", "skills", "compact")))
check("A6 the backend catalogue keeps the LOCAL actions for skills/plugins/compact",
      "const _SLASH_RUN = {" in UI
      and "skills: () => openSkillMenu()," in UI
      and "plugins: () => openPluginMenu()," in UI
      # 2026-11-24: the session is passed through (`/compact` targets the chat it was
      # typed in — efbcaac52d63).
      and "compact: (sid) => compactNow(sid)," in UI
      and "_SLASH_RUN[c.id] ? { run: _SLASH_RUN[c.id] } : {}" in UI)

# --------------------------------------------------------------- B: menu UI
check("B1 the menu is a listbox with named sections",
      'role="listbox" aria-label="commands"' in UI and 'h.className = "slashsec"' in UI)
check("B2 the sections are rendered in the frontier order",
      "addSection(\"plugins\")" in UI and "addSection(\"commands\")" in UI
      and 'addSection("skills · "' in UI)
check("B3 a row has an icon slot, a label, a hint and a key",
      'class="slashico"' in UI and 'class="slashmain"' in UI
      and 'class="slashhint"' in UI and 'class="slashkey"' in UI)
check("B4 the footer names the keys and the empty state is explicit",
      'foot.className = "slashfoot";' in UI and "⇥ complete · ↵ run · esc close" in UI
      and 'box.innerHTML = \'<div class="slashempty">' in UI)
check("B5 rows are styled by the stylesheet, not inline",
      'li.style.cssText = "padding:6px 10px' not in UI)
check("B6 the highlight is exposed to assistive tech",
      "it.el.setAttribute(\"aria-selected\"" in UI)

# ----------------------------------------------------------- C: plugin menu
check("C1 a plugin row opens the SAME menu in plugin mode",
      "function _openPluginMenu(p) {" in UI and "_setSlashPluginOnly(p.id);" in UI)
check("C2 `/plugins` is a submenu opener",
      "function openPluginMenu() {" in UI and "_slashPluginsOnly = true;" in UI)
check("C3 the submenu offers the whole plugin and its members",
      'addRow("/plugin:" + _plugin.name,' in UI
      and 'addSection("other members")' in UI)
check("C4 a plugin member is inserted as a normal skill token",
      'addRow("/" + s.name,' in UI
      and 'if (!_missing) _apply("/" + s.name + " ");' in UI)
check("C5 a missing member is listed but not runnable",
      '_missing ? "muted" : ""' in UI and "if (!_missing) _apply" in UI)
check("C6 the + menu exposes plugins",
      'data-a="plugins"' in UI and '/plugins</span>' in UI)

# ------------------------------------------------------- D: /plan and /spec
check("D1 send() intercepts /plan and /spec before /goal",
      r"const _docCall = raw.match(/^\/(plan|spec)\b[ \t]*([\s\S]*)$/i);" in UI
      and UI.index(r"const _docCall = raw.match(/^\/(plan|spec)") < UI.index(r'if (/^\/goal\b/i.test(msg))'))
check("D2 the queue still owns a NON-document command sent while a turn runs",
      # v1051b: /plan and /spec are decided FIRST — a live turn or a stuck
      # Knowledge ingest swallowed them silently ("/spec does nothing").
      # 2026-12-08: the doc-command queue branch also takes a compaction
      # (18f90caf7b0b); it must still precede the /goal handling.
      UI.index("if (turnSSE[sessionId] || compactionActive(sessionId)) {")
      < UI.index(r'if (/^\/goal\b/i.test(msg))'))
check("D3 an empty /plan keeps the text and says why",
      'toast("type the request after /" + _docKind, "warn"); return;' in UI)
check("D4 the call goes to the document endpoint, never to the chat stream",
      # v1051b re-pin: the POST carries an abort signal so a dead planner cannot
      # leave the pending card spinning for ever.
      # 2026-11-24: the body targets the validated session (`S` = the one captured
      # at send time), so a switch during planning cannot move the document.
      'api("POST", "/api/docs/" + kind, { session: S, prompt: ask }' in UI
      and '/api/chat' not in UI.split("async function _runDocCommand")[1][:1400])
check("D5 a failure restores the request in the composer",
      'inp.value = "/" + kind + " " + ask;' in UI)
check("D6 a real skill with the same name still wins",
      'String(s.name || "").toLowerCase() === _docCall[1].toLowerCase()' in UI)
check("D7 the document command is decided BEFORE the attachment and queue guards",
      # v1051b: a stuck Knowledge ingest or a live turn used to swallow /spec
      # silently (no bubble, no card, no HTTP request).
      UI.index("const _docCall = raw.match") < UI.index("if (_attachmentPending(sessionId))")
      and UI.index("const _docCall = raw.match") < UI.index("if (turnSSE[sessionId])"))

# --------------------------------------------------------------- E: doc bar
check("E1 the bar is durable markup next to the goal bar",
      'id="docBar"' in UI and 'id="docTitle"' in UI and 'id="docBadge"' in UI)
check("E2 approve/reject/unlock are named controls",
      'data-call="docApprove"' in UI and 'data-call="docReject"' in UI
      and 'data-call="docUnlock"' in UI
      and 'aria-label="approve the document"' in UI
      and 'aria-label="reject the document"' in UI
      and 'aria-label="unlock plan mode"' in UI)
check("E3 the bar reads the backend, not a local guess",
      "async function loadDocBar() {" in UI
      and 'api("GET", "/api/docs?session=" + encodeURIComponent(sid))' in UI)
check("E4 the bar follows a session switch, a reload and a finished turn",
      "loadDocBar();       // a81b48468504: the plan/spec bar follows the session" in UI
      and "loadCosts(); loadDocBar();" in UI
      and "linkifyAll(); loadDocBar();" in UI)
check("E5 approve/reject are disabled while a turn is streaming",
      "const busy = !!turnSSE[sid];" in UI and '$("docApprove").disabled = busy;' in UI)
check("E6 a stale file is never presented as usable",
      'badge.textContent = a.stale ? "file missing"' in UI and '$("docTitle").disabled = !a || !!a.stale;' in UI)
check("E7 the transcript card is a view of the same record",
      "function _renderDocCard(r) {" in UI
      and 'd.querySelector(".dc-approve").onclick = () => docApprove();' in UI)
check("E8 every decision is an SSE event",
      '"docs.created": () => loadDocBar(),' in UI and '"docs.approved": () => loadDocBar(),' in UI
      and '"docs.rejected": () => loadDocBar(),' in UI and '"docs.unlocked": () => loadDocBar(),' in UI)

# ---------------------------------------------------------------- F: styling
check("F1 the bar reuses the goal-bar anatomy and theme tokens",
      "#docBar {" in UI and "#docBar.approved" in UI and "#docBar.stale" in UI
      and "var(--acc)" in UI.split("#docBar {")[1][:600])
check("F2 the menu panel has sections, a sticky footer and a muted row",
      "#slashMenu .slashsec {" in UI and "#slashMenu .slashfoot {" in UI
      and "#slashMenu .slashrow.muted {" in UI)
check("F3 the phone rule gives the panel the composer width",
      "@media (max-width: 560px) {" in UI and "#slashMenu { left: 8px !important; right: 8px !important; }" in UI)
check("F4 the card is styled from the same vocabulary",
      ".docCard {" in UI and ".docCard .dc-acts {" in UI)

# ------------------------------------------------------- G: server agreement
check("G1 the server resolves plugin: tokens",
      r'_SKILL_SLASH_RE = re.compile(r"(^|\s)/([A-Za-z0-9_.\-:]+)")' in AGENT
      and 'low.startswith("plugin:")' in AGENT and "_slash.plugin_block(name)" in AGENT)
check("G2 a UI command is never mistaken for a skill",
      # 2026-11-25 (efbcaac52d63 I2): the set is derived from `core/slash.RESERVED`; the old
      # hand-typed literal had drifted (status/new/context/ctx/restart missing).
      "from longrun.core.slash import RESERVED" in AGENT
      and "_UI_SLASH_TOKENS = set(_SLASH_RESERVED)" in AGENT)
check("G3 the backend catalogue owns plan/spec/plugins",
      '{"id": "plan"' in SLASH and '{"id": "spec"' in SLASH and '{"id": "plugins"' in SLASH)
check("G4 the chips understand the plugin token",
      't.indexOf("plugin:") === 0' in UI)

# ------------------------------------- H: /reset, /unlock and the removable bar
# Live 2026-11-16: (a) there was no /reset at all; (b) the plan/spec bar stayed on
# screen for ever after a command and no control could remove it; (c) an attached
# image in the composer could not be opened. Every pin below is one of those.
check("H1 the fallback and the backend both carry /reset and /unlock",
      'id: "reset"' in UI and 'id: "unlock"' in UI
      and '{"id": "reset"' in SLASH and '{"id": "unlock"' in SLASH)
check("H2 both commands run LOCALLY through the one action map",
      # 2026-11-24: the session captured at send time is passed through (efbcaac52d63).
      "reset: (sid) => resetChat(sid)," in UI and "unlock: (sid) => docUnlock(sid)," in UI)
check("H3 /reset reuses the ONE session-creation path (no second creator)",
      "async function createSession(title, ws) {" in UI
      and "async function createNewSession() {" in UI
      and "const r = await createSession($(\"nsTitle\").value, $(\"nsWs\").value);" in UI
      and "const r = await createSession(\"\", ws);" in UI
      and UI.count('api("GET", "/api/sessions/new?') == 1)
check("H4 the bar ALWAYS offers unlock (proposed and approved included)",
      '$("docUnlock").hidden = false;' in UI
      and '|| proposed;' not in UI.split('$("docUnlock").hidden')[1][:80])
check("H5 /unlock is honest: it forgets the record, the file stays",
      "leave this document's mode?" in UI and "the file stays on disk" in UI)
check("H6 a composer attachment chip opens like its transcript twin",
      "function _attPath(a) {" in UI
      and '_openAttachment((a.visual || _isImage(p)) ? "img" : "file", p);' in UI
      and 'class="attopen"' in UI)
check("H7 open and remove are SIBLING buttons (no nested interactive control)",
      "role=\"' + (p" not in UI
      and "row.querySelectorAll(\".attopen\").forEach" in UI
      and 'class="attchip" data-i="' in UI
      and ".attchip .attopen:focus-visible" in UI)

# ------------------------------- I: the exceptions of autonomous session usage
check("I1 a document command sent while a turn runs is QUEUED, not dropped",
      # 2026-12-08: the busy test also holds during a COMPACTION (18f90caf7b0b).
      "if (turnSSE[sessionId] || compactionActive(sessionId)) {\n      enqueueMsg({ raw: raw, text: raw, atts: [] });" in UI
      and 'toast("/" + _docKind + " queued' in UI)
check("I2 /unlock refuses mid-turn, exactly like the disabled ⏏",
      'toast("a turn is running — /unlock when it finishes", "warn"); return null;' in UI)
check("I3 a session switch hides the old bar synchronously (reset and rail)",
      "function _docBarForget() {" in UI
      and UI.count("_docBarForget();") >= 2
      and UI.index("_docBarForget();") < UI.index("async function loadDocBar()"))
check("I4 a planner that lands after a session switch never paints the new chat",
      "if (sid !== sessionId) {" in UI.split("async function _runDocCommand")[1][:2600])
check("I5 a dead service says so, instead of a raw fetch error",
      "the service did not answer (restart or network)" in UI)
check("I6 an empty /unlock says there is nothing to unlock",
      'toast("no document or plan mode in this session", "warn"); return null;' in UI)
check("I7 a new/reset session shows ITS queue, never the one it left",
      "renderQueue();   // JAG-174: the NEW session's queue" in UI)
check("I8 /reset starts with an empty composer (no attachment from the old chat)",
      # 2026-11-24: the body grew a target guard + the workspace read, so the window is
      # wider; the assertion (the attachments are cleared) is unchanged.
      "_setAttachments([]); _renderAttach(); _renderPendingCtxItems();" in UI.split("async function resetChat")[1][:1400])
check("I9 a flushed /plan never wipes the box or the operator's draft",
      "if (text === undefined) {\n      inp.value = \"\"; if (inp.style) inp.style.height = \"\"; _draftClear(sessionId);\n    }" in UI)
check("I10 /plan says it ignores composer attachments (the planner has no tools)",
      "does not include the \" + _attachments.length" in UI)
check("I11 the send button says a /command QUEUES while a turn runs (never steered)",
      # Operator asked: "does commands enter in chat queue or steer as other messages?".
      # 5955a8841bda C3 pins the BEHAVIOUR (a command is never steered); this pins that the UI
      # hint tells the truth about it instead of echoing the steer wording.
      # 2026-12-13: the hint was reworded in 15-feed.js:236 to
      # "... never steered (Enter) · Esc stops the turn"; pin the stable claim.
      "a /command is never steered" in UI
      and "waits for the next turn" in UI)

# ---- J: the catalogue is built ONCE per request (2026-12-08) -------------------
# Measured: `market.catalog()` normalises 20,050 rows in 105–230 ms, and `/api/slash`
# called it TWICE (once through `installed()`, once through `_live_catalog()`), so a
# boot/session-switch paid 322 ms on the single-GIL server. The map is now built once
# and passed down; this counts the calls on the real code path.
import tempfile as _tf  # noqa: E402
_TMP = _tf.mkdtemp(prefix="sf-slash-one-")
for _k, _v in {"LONGRUN_DATA_DIR": "d", "LONGRUN_CONFIG_DIR": "c",
               "LONGRUN_SESSIONS_DIR": "s"}.items():
    os.environ[_k] = os.path.join(_TMP, _v)
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.core import market as _mkt  # noqa: E402
from longrun.core import slash as _slash  # noqa: E402

_CALLS = {"n": 0}
_real_catalog = _mkt.catalog


def _counting_catalog():
    _CALLS["n"] += 1
    return _real_catalog()


_mkt.catalog = _counting_catalog
try:
    _slash.plugins()
finally:
    _mkt.catalog = _real_catalog
check("J1 plugins() builds the marketplace catalogue ONCE, not twice",
      _CALLS["n"] == 1, _CALLS)

print("\n---\nv1053: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
