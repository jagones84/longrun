#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (WebUI: single-line composer + chat todo-group expand/collapse-all (JAG-427).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""8a2cfa591b5c — WebUI: single-line composer + chat todo-group expand/collapse-all (JAG-427).

Two UI complaints pinned at the static level:

  1. The composer toolbar must NEVER grow a "multi-floor" stack when the chat column
     is narrow — it stays one row and only the model label shrinks.
  2. The chat todo groups (<details.tctree>) get expand-all / collapse-all controls,
     mirroring the sessions rail's ▲/▼, placed so they cost no horizontal space.

Deterministic (no model, no network).

Run: python3 tests/acceptance/8a2cfa591b5c_composer_tree.py
"""
import os
import re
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



def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


HTML = _read_spa(REPO)

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


# --- 1: the composer bar is a single row -------------------------------------
check("1a #composerBar is `flex-wrap: nowrap`",
      re.search(r"#composerBar \{ display: flex; align-items: center; flex-wrap: nowrap", HTML) is not None, "")
check("1b no media query re-enables wrapping on #composerBar",
      re.search(r"#composerBar \{ flex-wrap: wrap; \}", HTML) is None, "")
check("1c the model button uses available room and shrinks toward a glyph",
      re.search(
          r"#composerBar \.cb-right \.model-wrap > button \{ max-width: 100%;"
          r" min-width: 34px;\s*flex: 0 1 auto;",
          HTML,
      ) is not None, "")
check("1d the right group no longer wraps at <=920px",
      re.search(r"#composerBar \.cb-right \{ flex-wrap: nowrap; justify-content: flex-end", HTML) is not None, "")

# --- 2: the chat todo-group controls -----------------------------------------
check("2a the control markup exists", 'id="toolsBar"' in HTML, "")
check("2b ONE toggle drives the groups (d2e58ffba442: no second button for the same job)",
      'data-call="toggleGroups"' in HTML
      and 'data-call="expandAllTodos"' not in HTML
      and 'data-call="collapseAllTodos"' not in HTML, "")
for fn in ("toggleGroups", "toggleThoughts", "_updateTreeTools", "_allTodos"):
    check("2c the %s() function is defined" % fn, ("function " + fn + "(") in HTML, "")
check("2d the functions target the chat's <details.tctree> groups",
      'querySelectorAll("details.tctree")' in HTML, "")
check("2e the control is kept in sync from _updateNowBar",
      "_updateTreeTools();   // JAG-427" in HTML, "")
check("2f there is a CSS rule for the control", "#toolsBar {" in HTML, "")
check("2g it is a vertical flex panel (a layout column, not floating)",
      re.search(r"#toolsBar \{[^}]*flex-direction: column;", HTML) is not None, "")

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
