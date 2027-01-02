#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the chat column uses the full horizontal space (JAG-431l).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""99df9402ac71 — the chat column uses the full horizontal space (JAG-431l).

The AI answer bubbles were capped at `max-width: 860px` while the tool cards spanned
the whole chat column, so on a wide deck the answers wasted a large right margin. The
per-message cap is removed: a message (`.msg`) now uses the full width of `#log`,
consistent with the tool cards. Pins the fix in `webui/index.html`.

Deterministic, reads the source as text (no browser). Run: python3 tests/acceptance/99df9402ac71_chat_full_width.py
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

IDX = os.path.join(REPO, "webui", "index.html")

idx = _read_spa(REPO)

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


check("1a the message cap is gone — .msg uses the full width",
      ".msg { margin-bottom: 16px; max-width: 100%; }" in idx)
check("1b no 860px message cap remains", "max-width: 860px" not in idx)
check("1c the chat log itself is not width-capped",
      "#log { flex: 1; min-height: 0; overflow-y: auto; padding: 24px 28px; scroll-behavior: smooth; }" in idx)

print("---")
okc = sum(results)
print("\nv440: %d/%d PASS" % (okc, len(results)))
sys.exit(0 if okc == len(results) else 1)
