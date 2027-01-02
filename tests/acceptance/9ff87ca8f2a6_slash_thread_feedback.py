#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (a `/` UI command leaves a trace IN THE THREAD, and `/plugins` lists plugins.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""9ff87ca8f2a6 — a `/` UI command leaves a trace IN THE THREAD, and `/plugins` lists plugins.

Operator (2026-11-29): *"Se lancio comandi come status non succede nulla nel chat thread
controlla by design tutti se ci sono bugs."*

Two defects, one audit:
  A  every `/` UI command (`status`, `context`, `models`, `skills`, `plugins`, `unlock`,
     `new`, `compact`) DID open its modal/popover/toast and DID work, but wrote NOTHING
     in the chat thread — so a working command looked dead, the exact class `/restart`
     was fixed for on 2026-11-25. `_echoUiCommand` now writes ONE row with the token in
     the chat it was typed in; the two commands that already own their thread rows
     (`goal`/`plan`/`spec` reach the model; `restart` writes its own) and `/reset` (the
     wipe IS the feedback) are never echoed twice.
  B  `/plugins` rendered the COMMAND menu (because `cmds` fell through when no plugin
     was installed) instead of the plugin list and its "no installed plugins" empty
     state. `_pluginsMode` suppresses `cmds` and the skill catalogue.

Static pin (a `/` command is a composer action; no model, no network, no server).

Run: python3 tests/acceptance/9ff87ca8f2a6_slash_thread_feedback.py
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

HTML = _read_spa(REPO)

results = []


def check(name, cond, extra=""):
    ok = bool(cond)
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(extra)[:300]) if extra else ""))


def _between(start, end, src=HTML):
    i = src.find(start)
    if i < 0:
        return ""
    j = src.find(end, i)
    return src[i:j if j >= 0 else len(src)]


ECHO = _between("function _echoUiCommand(id, sid) {", "\n}")
SEND = _between("async function send(text, display, atts) {", "\n  let msg = raw;")
MENU = _between('cmds.forEach(c => addRow("/" + c.id', "if (hits.length) {")
RENDER = _between("const _plugin = _slashPluginOnly", 'box.innerHTML = "";')

# ---- A: the UI command echoes its token in the chat it was typed in ---------
check("A1 _echoUiCommand exists (one helper, no per-handler copy)",
      "function _echoUiCommand(id, sid) {" in HTML)
check("A2 it echoes the token as a chat row",
      # 2026-01-01: the operator TYPED the command, so the echo names its source.
      'who("user", "/" + id, null, OPERATOR_SRC);' in ECHO, ECHO[:200])
check("A3 it only echoes in the chat that is on screen",
      "S !== sessionId" in ECHO and "const S = sid || sessionId;" in ECHO, ECHO[:200])
check("A4 /reset is not echoed (the wipe is the feedback)",
      'id === "reset"' in ECHO, ECHO[:200])
check("A5 /restart is not echoed twice (it writes its own two rows)",
      'id === "restart"' in ECHO and 'who("user", "/restart", null, OPERATOR_SRC)' in HTML)
check("A6 send() echoes the command BEFORE it runs, with the captured id",
      "_echoUiCommand(_tok, _cmdSid)" in SEND
      and SEND.find("_echoUiCommand(_tok, _cmdSid)") < SEND.find("_c.run(_cmdSid)"),
      [ln for ln in SEND.splitlines() if "echo" in ln.lower()][:3])
check("A7 picking the command from the menu echoes it too (one behaviour, twin paths)",
      "_echoUiCommand(c.id)" in MENU, MENU[-260:])

# ---- B: /plugins lists plugins, never the command list ----------------------
check("B1 the plugins-only mode is a real mode",
      "const _pluginsMode = _slashPluginsOnly && !_plugin;" in RENDER, RENDER[:200])
check("B2 commands are suppressed in BOTH submenu modes",
      "const cmds = (_skillsMode || _pluginsMode) ? [] : _slashCmdHits(q);" in RENDER)
check("B3 the skill catalogue is suppressed in plugins mode",
      "} else if (_pluginsMode) {" in RENDER and "_matched = [];" in RENDER)
check("B4 the empty state can be reached (all three lists empty in plugins mode)",
      # the guard that shows "no installed plugins" needs cmds AND hits empty too
      "if (!plugs.length && !cmds.length && !hits.length && !_plugin) {" in RENDER
      and "no installed plugins" in RENDER)

# ---- C: no second truth — the echo never ships prose to the model -----------
BACKEND = _between("const _SLASH_RUN = {", "\n};")
check("C1 the echo is a UI notice only (DOM `who`, never a chat POST)",
      "$.ajax" not in ECHO and "api(" not in ECHO and "send(" not in ECHO, ECHO[:200])
check("C2 the catalogue still re-attaches every UI action by id (unchanged)",
      "status: (sid) => openSessionStatus(sid)" in BACKEND
      and "context: (sid) => openContextDetails(sid)" in BACKEND
      and "models: () => openModelMenu()" in BACKEND)

print("---")
ok = sum(results)
print("9ff87ca8f2a6: %d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
