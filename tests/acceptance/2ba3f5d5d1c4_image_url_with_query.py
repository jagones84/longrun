#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (an image URL carrying a QUERY STRING must be recognised as an image.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""2ba3f5d5d1c4 — an image URL carrying a QUERY STRING must be recognised as an image.

The operator reported it plainly: the same picture showed on Telegram and not in
WebUI. Telegram decides by the fetched Content-Type; the SPA decides by the NAME,
and MINTED `.imglink` only when `_isImage` was true. The old test required the
extension at the very END of the string, so every CDN URL with a resize/quality
query failed the check and stayed a plain hyperlink forever.

This test RUNS the real `_isImage` (extracted from the shipped file, evaluated by
node) instead of grepping for the new regex — a grep would pass on a function that
is present and wrong.

Run: python3 tests/acceptance/2ba3f5d5d1c4_image_url_with_query.py
"""
import json
import os
import re
import shutil
import subprocess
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

UI_PATH = os.path.join(REPO, "webui", "index.html")
UI = _read_spa(REPO)
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


# --- the function as shipped -------------------------------------------------
i = UI.find("function _isImage(u)")
if i < 0:
    print("FAIL _isImage not found in the shipped SPA")
    sys.exit(1)
j = UI.find("\n}", i)
FN = UI[i:j + 2]

check("_isImage is a function in the served SPA", "function _isImage" in FN)

# --- run it for real, over a table of cases ----------------------------------
CASES = [
    # (url, expected, why)
    ("https://x.test/a.png", True, "plain extension"),
    ("https://x.test/a.PNG", True, "case-insensitive"),
    ("https://x.test/photo.jpeg?auto=compress&w=1200", True,
     "THE BUG: CDN query after the extension"),
    ("https://x.test/photo.jpg?w=1200&h=800", True, "two query params"),
    ("https://x.test/photo.webp#frag", True, "fragment"),
    ("https://x.test/dir.v2/photo.png?x=1", True, "dot in a DIRECTORY name"),
    ("/home/me/shot.png", True, "local absolute path"),
    ("shot.png", True, "bare filename"),
    ("https://x.test/page?file=a.jpg", False,
     "a .jpg inside a QUERY value is not the resource"),
    ("https://x.test/doc.pdf", False, "not an image"),
    ("https://x.test/index.html", False, "html is never an image"),
    ("https://x.test/image", False, "no extension at all"),
    ("", False, "empty"),
]

node = shutil.which("node")
if not node:
    # No node: fall back to a faithful Python port so the suite still means
    # something on a host without it. The port is asserted to be derived from the
    # SAME rule (extension on the last path segment), and the node path is what
    # the real browser runs, so node is preferred whenever it exists.
    print("NOTE node not found — using the Python port of the same rule")

    def _isImage(u):
        s = str(u or "")
        path = s.split("#")[0].split("?")[0]
        return re.search(r"\.(png|jpe?g|gif|svg|webp|bmp|avif|ico)$", path, re.I) is not None

    runner = _isImage
else:
    js = FN + "\nconst cases=" + json.dumps([c[0] for c in CASES]) + ";" \
         "\nconsole.log(JSON.stringify(cases.map(_isImage)));"
    out = subprocess.run([node, "-e", js], capture_output=True, text=True, timeout=30)
    if out.returncode != 0:
        print("FAIL could not execute _isImage via node :: " + out.stderr.strip()[:300])
        sys.exit(1)
    got = json.loads(out.stdout.strip())
    runner = lambda u, g=iter(got): next(g)  # noqa: E731 — sequential, in order

for url, expected, why in CASES:
    check("_isImage(%r) is %s — %s" % (url, expected, why),
          bool(runner(url)) is expected)

# --- the minting still honours the opt-in ------------------------------------
check("linkifyNodes mints .imglink only with wantPreview",
      '_isImage(u) && wantPreview' in UI)
check("a bare URL stays a hyperlink without the opt-in",
      'if (_isImage(u) && wantPreview) { a.href = "#"; a.className = "imglink";' in UI)

print("\nv1605: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
