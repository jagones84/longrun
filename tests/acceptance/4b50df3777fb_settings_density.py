#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (Settings and its dialogs use the rail's size.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""4b50df3777fb — Settings and its dialogs use the rail's size.

The window was the last surface still authored at the 14px/8-14px-padding scale:
full-size buttons, a prose line above every panel, and a dialog with the browse
affordance spelled out twice.

Contract:
  A) Compaction panel: the "Global policy — not session-specific" sentence left
     the body (the rule survives in the title tooltip).
  B) ONE rule sizes every Settings button like the rail's (11px / 4-9px).
  C) The main column uses the rail's padding rhythm.
  D) New session dialog: `folder` label, short placeholder, icon-only browse with
     an accessible name.

Run: python tests/acceptance/4b50df3777fb_settings_density.py
"""
import os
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

TMP = tempfile.mkdtemp(prefix="v639_")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_GRAPHS_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_THREADS_DIR"] = os.path.join(TMP, "threads")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
for d in ("cfg", "sessions", "graphs", "threads", "data"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def src(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


UI = _read_spa(REPO)

# ---- A. Compaction panel ------------------------------------------------------
check("A1 the panel intro sentence is gone",
      "Global policy — not session-specific. Click a config filename to open it." not in UI)
check("A2 the rule survives in the title tooltip",
      'title="global policy — not session-specific; click a config filename to open it"' in UI)

# ---- B/C. shell ---------------------------------------------------------------
check("B1 one rule sizes every Settings button like the rail",
      "#settingsWin button.ghost { font-size: 11px; padding: 4px 9px; border-radius: 8px; }" in UI)
check("C1 the main column uses the rail's padding",
      "#settingsWin .sw-main { flex: 1; min-width: 0; overflow-y: auto; padding: 10px 12px; }" in UI)

# ---- D. new session dialog ----------------------------------------------------
check("D1 the folder field lost the duplicated affordance",
      '<label class="remaining u-db u-mt10" for="nsWs">folder</label>' in UI
      and 'placeholder="empty = default folder"' in UI
      and "📁 browse…</button>" not in UI)
check("D2 browse is an icon button with an accessible name",
      'data-call="openDirPicker" aria-label="browse folders"' in UI)
check("D3 the dialog still creates through the same door",
      'id="nsTitle"' in UI and 'data-call="createNewSession"' in UI)

print("\nv639: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
