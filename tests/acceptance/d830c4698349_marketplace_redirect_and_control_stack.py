#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (Settings points at the Marketplace, and the Control deck stands alone.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""d830c4698349 — Settings points at the Marketplace, and the Control deck stands alone.

Operator, 2026-11-15:
  *"in MCP put a button that redirect to marketplace/mcps … the same in the skills
    settings panel … etcetera."*
  *"if open editors and pass to control page and squeeze it doesn't respond to close
    commands and commands in general and survive the page shift fix"*
  *"control page horrible squeeze demolish everything and mobile shall become one below
    the other."*

Three surfaces, three contracts:

  A) A Settings category that owns a catalogue (MCP, Connectors, Skills) carries ONE
     button that lands on the Marketplace filtered to THAT kind — no second catalogue,
     no second install path;
  B) while the Control deck owns the row the editor is hidden (it lived inside the
     `inert` `#app`, so it stayed visible and dead); it comes back unchanged, and a
     resize while it is not rendered must not clamp its float position to 0,0;
  C) below 1200px the deck is ONE column of full-width panels, never wrapped into a
     second off-screen column, never shrunk to strips, and the deck scrolls.

Deterministic: static contract on webui/index.html, webui/assets/editor.js and
src/longrun/orbit/web/orbit.html.
Run: python3 tests/acceptance/d830c4698349_marketplace_redirect_and_control_stack.py
"""
import os
import sys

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
ED = open(os.path.join(REPO, "webui", "assets", "editor.js"), encoding="utf-8").read()
ORBIT = _read_deck(REPO)

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# ---- A: Settings -> Marketplace, one button per catalogue ---------------------
OMK = UI[UI.find("function openMarketKind(kind)"):]
OMK = OMK[:OMK.find("\n}\n")]
check("A1 one opener closes Settings, filters the catalogue, then shows it",
      "function openMarketKind(kind)" in UI
      and "closeSettings();" in OMK
      and "window.LRMkt.state.manage = false;" in OMK
      and 'window.LRMkt.state.kind = String(kind || "all");' in OMK
      and "showMarket();" in OMK)
check("A2 the MCP panel points at the MCP section",
      'data-call="openMarketKind" data-args=\'["mcp"]\'' in UI)
check("A3 the Connectors panel points at connectors",
      'data-call="openMarketKind" data-args=\'["connector"]\'' in UI)
check("A4 the Skills panel points at skills",
      'data-call="openMarketKind" data-args=\'["skill"]\'' in UI)
check("A5 exactly the three catalogue panels grew a door (no invented surface)",
      UI.count('data-call="openMarketKind"') == 3,
      UI.count('data-call="openMarketKind"'))
check("A6 every door is named for hover and for a screen reader",
      UI.count('title="browse MCP servers in the Marketplace"') == 1
      and UI.count('title="browse connectors in the Marketplace"') == 1
      and UI.count('title="browse skills in the Marketplace"') == 1
      and 'aria-label="browse' in UI or 'title="browse' in UI)
check("A7 the kinds are the four the catalogue really has",
      '"plugin", "skill", "mcp", "connector"' in
      open(os.path.join(REPO, "webui", "assets", "market.js"), encoding="utf-8").read())

# ---- B: the editor stands down under Control, and comes back -----------------
check("B1 the editor is hidden while the deck owns the row",
      "body.control-on #editorDock { display: none !important; }" in UI)
check("B2 that rule is page-scoped, not a global hide",
      "body.control-on #editorDock" in UI and "#editorDock { display: none" not in UI.split("body.control-on #editorDock")[0][-200:])
check("B3 Sessions un-inerts the app and re-seats the dock",
      'app.removeAttribute("inert")' in UI and "_dockControlSettle();" in UI)
check("B4 a not-rendered dock is never clamped (the float keeps its place)",
      "if (!r.width && !r.height) return;" in ED)

# ---- C: one panel under the other below 1200px ------------------------------
check("C1 the narrow deck is a COLUMN that never wraps",
      "main.view-cols .deckBody.vrows{flex-direction:column;flex-wrap:nowrap;" in ORBIT)
check("C2 the stack scrolls instead of clipping the last panel",
      "overflow-y:auto;overflow-x:hidden}" in ORBIT)
check("C3 a stacked panel keeps a readable floor and never shrinks",
      "main.view-cols .deckBody section.panel[data-panel]{width:100%;max-width:100%;min-width:0;"
      in ORBIT
      and "flex:0 0 auto !important;min-height:320px !important}" in ORBIT)
check("C4 an explicit rows view stacks its columns too",
      "main.view-cols .vrow{flex-direction:column;overflow:visible}" in ORBIT
      and "main.view-cols .vrow > section.panel[data-panel]," in ORBIT)
check("C5 the row splitter and row heights cannot fight the stack",
      ".rz-vrow{display:none}" in ORBIT
      and ".vrow{height:auto !important;flex:0 0 auto !important}" in ORBIT)
check("C6 the narrow breakpoint is ONE number (1200px), no 1100px left",
      "max-width:1100px" not in ORBIT and "max-width:1200px" in ORBIT)
check("C7 the JS agrees with the CSS: no rows layout below 1200px",
      'if (window.matchMedia("(max-width:1200px)").matches) return; // mobile stack' in ORBIT
      and 'if (window.matchMedia("(max-width:1200px)").matches) {' in ORBIT)
check("C8 crossing down tears an existing rows layout down",
      "if (d.classList.contains(\"vrows\")) this._layoutViewCols();" in ORBIT
      and "this._vlastNCols = 0;" in ORBIT)
check("C9 the deck rail becomes a top strip at the same breakpoint",
      "#deckRail{flex-direction:row;align-items:center;overflow-x:auto;overflow-y:hidden;" in ORBIT)

print("---")
passed = sum(results)
print("d830c4698349: %d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
