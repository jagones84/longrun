#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (Markdown file links in chat replies open in the editor.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""b61db7caf34a — Markdown file links in chat replies open in the editor.

Deterministic source-contract checks. Web links and fragments must keep normal
navigation; local filesystem paths must use the existing editor path.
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


def check(name: str, ok: bool, detail: str = "") -> None:
    """Record and print one deterministic source-contract check."""
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


# 2026-12-04: linkifyNodes took a wantPreview flag — the split follows the real signature.
linkifier = HTML.split("function linkifyNodes(root, wantPreview)", 1)[1].split(
    "function linkifyFiles", 1
)[0]
helper = HTML.split("function _markdownFilePath(", 1)
helper_body = helper[1].split("\nfunction ", 1)[0] if len(helper) == 2 else ""

check("Markdown anchors are classified as local file links",
      'root.querySelectorAll("a[href]")' in linkifier
      and "_markdownFilePath(a.getAttribute(\"href\"))" in linkifier)
check("local Markdown file links prevent navigation and open the editor",
      'root.querySelectorAll("a.filelink")' in linkifier
      and "e.preventDefault();" in linkifier
      and "await openInEditor(p)" in linkifier)
check("absolute and percent-encoded local paths are normalized",
      "decodeURIComponent" in helper_body
      and "ref.split(/[?#]/, 1)" in helper_body)
check("file:// local URLs decode to paths; other schemes and fragments stay untouched",
      "^file:" in helper_body
      and "^[a-z][a-z\\d+.-]*:" in helper_body
      and 'ref[0] === "#"' in helper_body
      and "protocol" not in helper_body)
check("plain-text file paths remain linkified",
      "root.querySelectorAll(\"a.filelink\")" in linkifier
      and "READABLE_RE.source" in HTML)

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
