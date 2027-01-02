#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the UI must not count CLOSED states as open (JAG-307).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""7caf228c886f — the UI must not count CLOSED states as open (JAG-307).

After JAG-306 closed the job's todos, the coordinator session still LOOKED
unfinished: its graph has 22 done + 3 superseded, yet the deck's TASKS chip said
"3 open / 25" and the panel could resurface old plans' steps. `superseded` and
`cancelled` are CLOSED. Locked here (marker checks on the UI sources):
  * the deck chip counts ONLY truly-open statuses (todo/doing/blocked);
  * the Plan panel mark table renders `superseded` as closed;
  * the panel never falls back to the UNION of every plan's nodes.

Deterministic, no browser. Run: python3 tests/7caf228c886f_open_count.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read_console(_root):
    """console.html plus its extracted assets as one source string (M4).

    Same contract as _read_deck(): console.css + console.js, wrapped in
    <style>/<script> tags so the text mirrors the pre-split inline layout."""
    import io as _io
    import re as _re
    with _io.open(os.path.join(_root, "webui", "console.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    _refs = _re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html)
    for _rel in _refs:
        if not _rel.startswith("/assets/console"):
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

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


deck = _read_console(REPO)
ui = _read_spa(REPO)

# --- deck TASKS chip: count only truly-open -------------------------------------
check("deck defines the truly-open set", 'const _OPEN = ["todo", "doing", "blocked"]' in deck)
check("deck counts via the truly-open set", "_OPEN.includes(String(n.status))" in deck)
check("deck no longer counts every non-done node as open",
      '.filter(n => String(n.status) !== "done").length + " open' not in deck)

# --- plan panel: closed states + no union fallback ------------------------------
check("panel renders superseded as closed (mark table)",
      'superseded: "⊘"' in ui)
check("panel no longer falls back to the union of all plans",
      "_nodes = _pn.length ? _pn : (graph.nodes || []);" not in ui)
check("panel falls back to the LATEST plan that has steps", "_maxp" in ui
      and "=== _maxp" in ui)
check("fallback explicitly labels the prior plan as history",
      "Current plan " in ui and "is empty; showing historical plan " in ui)

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
