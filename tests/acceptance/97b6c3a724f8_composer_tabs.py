#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (composer toolbar never wraps; editor tabs expose their path + copy-path.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""97b6c3a724f8 — composer toolbar never wraps; editor tabs expose their path + copy-path.

JAG-282 (user): the composer toolbar wrapped onto a second line and looked broken,
and the open editor tabs gave no way to know a file's full path / whether it is in
the workspace, nor to copy it.

Locked here:
  * the composer bar is ALWAYS one row (JAG-427): the model picker is the only flexible
    element and it shrinks toward a glyph before anything can wrap or overlap;
  * every editor tab shows its full path on hover and has a right-click menu with
    'copy path' (mirroring the file tree), a 'close all' action, and an
    outside-the-workspace marker (tab + status bar). Clicking a tab reveals the
    file in the tree (JAG-494: that moved off the menu onto the click itself).

Deterministic, no live server. Run: python3 tests/97b6c3a724f8_composer_tabs.py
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


results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


ui = _read_spa(REPO)
with open(os.path.join(REPO, "webui", "assets", "editor.js"), encoding="utf-8") as f:
    ed = f.read()

# --- 1) composer toolbar: grouped, one row when it fits, never clipped --------
check("the composer toolbar is grouped into left/right clusters",
      'class="cb-left"' in ui and 'class="cb-right"' in ui
      and "#composerBar .cb-right { margin-left: auto" in ui)
check("the bar stays ONE row — never wraps to a second floor (JAG-427)",
      "#composerBar { display: flex; align-items: center; flex-wrap: nowrap; gap: 6px 8px; }" in ui)
# JAG-427: the old phone-wrap caused a broken "multi-floor" stack; now every width keeps a
# single row and only the model button shrinks (down to its ▾ glyph), so no control overlaps.
check("no media query re-enables wrapping on the composer bar",
      "#composerBar { flex-wrap: wrap; }" not in ui
      and "#composerBar { flex-wrap: nowrap; }" in ui)
check("the model picker uses available room and truncates only when squeezed",
      "#composerBar .cb-right .model-wrap > button { max-width: 100%; min-width: 34px;" in ui
      and "#composerBar .mname { min-width: 0; flex: 0 1 auto;" in ui)
check("the model label targets .mname (robust, keeps the caret)",
      'b.querySelector(".mname")' in ui and 'class="mname"' in ui)
# 4aafef005a00: the shortcut left the placeholder (it made the field look like a paragraph);
# it lives in the send button tooltip, which is the discoverable copy.
# 3161b700a577: Enter itself sends now, so the tooltip documents Enter (+ Shift for a newline).
check("the composer documents the send shortcut (button tooltip)",
      'title="send (Enter — Shift+Enter for a newline)"' in ui)
# JAG-427 / a54de72b9855: on a narrow width the RIGHT group stays ONE row and the model
# label shrinks (min-width:34px) instead of wrapping; the popover now anchors to the
# full composer bar (the right group was only 217 px and cut 25 of 45 model names).
check("the phone right group stays ONE row and lets the model shrink",
      "#composerBar .cb-right { flex-wrap: nowrap; justify-content: flex-end; position: static; }" in ui
      and "#composerBar .cb-right .model-wrap > button { min-width: 34px; }" in ui)
check("the mobile model menu re-anchors to the composer bar (wide, on screen)",
      "#composerBar .cb-right .model-wrap { position: static; min-width: 0; }" in ui
      and "#modelMenu { left: auto; right: 0; width: min(560px, 100%); }" in ui)

# --- 2) editor tabs: path, copy-path menu, outside-workspace marker ----------
check("a tab shows its full path on hover",
      "b.title = temp ?" in ed and "outside the session workspace" in ed)
check("right-clicking a tab opens a menu",
      "function showTabMenu" in ed and "b.oncontextmenu" in ed)
check("the tab menu copies the path (like the file tree)",
      'mk("⧉ copy path"' in ed and "copyPath(t.path)" in ed)
check("the tab menu offers a close-all command",
      "function closeAllTabs" in ed and 'mk("✕✕ close all"' in ed)
check("clicking a tab reveals the file in the tree (reveal moved off the menu)",
      "function revealInTree" in ed
      and "activate(i); if (!temp && _inWorkspace(t.path)) revealInTree(t.path);" in ed)
check("reveal is no longer a menu item",
      'mk("🔎 reveal in file tree"' not in ed)
check("an outside-the-workspace tab is marked",
      "function _inWorkspace" in ed and ".ed-tab.ext" in ed and "ext-i" in ed)
check("the status bar flags a file outside the workspace",
      "outside the workspace" in ed)
check("the tree context menu is reused (copy path already exists)",
      'mk("⧉ copy path", () => copyPath(path))' in ed)

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
