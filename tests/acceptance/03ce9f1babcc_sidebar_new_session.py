#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the create-session entry stays visible as the sidebar narrows.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""03ce9f1babcc — the create-session entry stays visible as the sidebar narrows.

296680ba48ca superseded the inline "title input + new" row: the rail top is now ONE
compact toolbar, the ＋ opens the new-session DIALOG (which already owns the
name field `#nsTitle` and the workspace picker), and the search field appears
only when the magnifier is pressed. What must NOT regress is the reason this
test exists: the create entry is never squeezed out of the panel.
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

UI = _read_spa(REPO)

checks = []


def check(name, passed):
    checks.append(bool(passed))
    print(("PASS " if passed else "FAIL ") + name)


btn = re.search(r'<button[^>]*id="railNew"[^>]*>', UI)
btn_rule = re.search(r"\.rail-btn\s*\{([^}]*)\}", UI)

check("A1 the create entry is a compact icon button in the rail toolbar",
      bool(btn) and 'data-call="newSession"' in btn.group(0))
check("A2 it is a FIXED-size hit area (never squeezed by a narrowing rail)",
      bool(btn_rule)
      and re.search(r"flex\s*:\s*0\s+0\s+auto", btn_rule.group(1))
      and re.search(r"width\s*:\s*26px", btn_rule.group(1))
      and re.search(r"height\s*:\s*26px", btn_rule.group(1)))
check("A3 the session NAME lives in the dialog (#nsTitle), not in a rail input",
      'id="nsTitle"' in UI and 'id="sessInp"' not in UI
      and "newSession()" in UI)
check("A4 the old inline title row is gone (no dead CSS/ids)",
      "#sessInp" not in UI and 'id="sessionCreate"' not in UI)

print("---")
print("%d/%d PASS" % (sum(checks), len(checks)))
sys.exit(0 if all(checks) else 1)
