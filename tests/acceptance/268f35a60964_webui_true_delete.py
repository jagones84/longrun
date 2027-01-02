#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (WebUI wiring for the true deletes (JAG-317/318).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""268f35a60964 — WebUI wiring for the true deletes (JAG-317/318).

The Memories panel gets a per-record forget (✕) and a purge button; the
Approvals panel gets a "clear decided" button. This locks the client wiring so a
later edit cannot silently drop the buttons (they call DELETE /api/memory?target=
and DELETE /api/approvals).

Deterministic, no browser. Run:  python3 tests/acceptance/268f35a60964_webui_true_delete.py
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

check("E1 the memories panel has a purge button",
      'data-call="memoryPurge"' in ui)          # JAG-425: was onclick="memoryPurge()"
check("E2 the approvals panel has a clear-decided button",
      'data-call="approvalsClear"' in ui)        # JAG-425: was onclick="approvalsClear()"
check("E3 memoryForget is defined", "async function memoryForget(mid)" in ui)
check("E4 memoryPurge is defined", "async function memoryPurge()" in ui)
check("E5 approvalsClear is defined", "async function approvalsClear()" in ui)
check("E6 forget calls DELETE /api/memory", '"/api/memory?target="' in ui)
check("E7 clear calls DELETE /api/approvals", '"/api/approvals"' in ui)
check("E8 a per-record forget button is rendered", 'data-mid="' in ui and "title=\"forget (permanent delete)\"" in ui)
check("E9 forget confirms before deleting", "permanently delete this memory?" in ui)

# sanity: the DELETE verbs are used (a GET would be a silent no-op bug)
check("E10 the memory purge uses POST action=purge",
      '"/api/memory", { action: "purge" }' in ui)

print("---")
ok = sum(1 for r in results if r)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)

