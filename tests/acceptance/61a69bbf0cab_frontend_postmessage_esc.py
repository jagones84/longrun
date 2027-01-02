#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (two frontend fixes from the 2026-11-27 audit (CodeQL JS).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""61a69bbf0cab — two frontend fixes from the 2026-11-27 audit (CodeQL JS).

  A  `editor.js` `esc()` escaped `&`, `<`, `>` but not `"`/`'`, yet it is used
     inside HTML attributes (`data-sheet="…"`). A sheet name carrying a quote
     could break out of the attribute — incomplete attribute sanitisation
     (codeql `js/incomplete-html-attribute-sanitization`). Pinned: quotes escape.
  B  four `postMessage(…, "*")` calls targeted every origin, while two other call
     sites already used `location.origin` (codeql `js/cross-window-information-leak`).
     Every one of them reads `contentDocument` first, so the target is same-origin.
     Pinned: no `"*"` target remains.

Source-level assertions (the UI is one big HTML/JS file read as text); no browser.

Run:  python3 tests/acceptance/61a69bbf0cab_frontend_postmessage_esc.py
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


FAILED = []
CHECKS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" — %s" % (detail,)) if detail else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as fh:
        return fh.read()


ED = read("webui", "assets", "editor.js")
UI = _read_spa(REPO)

# ── A · esc() neutralises quotes ────────────────────────────────────────────
_esc = ED[ED.index("function esc("):ED.index("function esc(") + 260]
check("A1 esc() escapes the double quote",
      "&quot;" in _esc, _esc[:120])
check("A2 esc() escapes the single quote",
      "&#39;" in _esc, _esc[:120])
check("A3 esc() still escapes &, <, >",
      all(t in _esc for t in ("&amp;", "&lt;", "&gt;")))

# ── B · no postMessage targets "*" ──────────────────────────────────────────
_wild = [m.start() for m in re.finditer(r"postMessage\([^;]*?,\s*\"\*\"\s*\)", UI)]
check("B1 no postMessage uses the wildcard target", not _wild,
      "%d occurrence(s)" % len(_wild))
check("B2 the same-origin targets are explicit",
      UI.count("location.origin") >= 4, str(UI.count("location.origin")))

print()
if FAILED:
    print("FAILED %d/%d: %s" % (len(FAILED), len(CHECKS), ", ".join(FAILED)))
    sys.exit(1)
print("OK %d/%d" % (len(CHECKS), len(CHECKS)))
