#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (an image URL must be promoted even when `marked` already linked it.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""a99c39efdcb6 — an image URL must be promoted even when `marked` already linked it.

The operator's report was exact: "non vedo l'immagine". A correct `_isImage` was
NOT enough, because `_inlineImages` only reads `.imglink` and the only place that
minted it for a URL was the text-node branch of `linkifyNodes` — which REJECTS
every text node under an `<a>`. `marked` turns a bare URL into `<a href>` BEFORE
linkify ever runs, so that branch was unreachable for the case that matters.

This test drives the REAL functions in node over the REAL markdown path, using a
minimal DOM shim, so it fails if the promotion is missing, mis-gated, or applied
without the opt-in.

Run: python3 tests/acceptance/a99c39efdcb6_promote_linked_image.py
"""
import json
import os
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


def fn(name, ends="\n}\n"):
    i = UI.find("function %s(" % name)
    if i < 0:
        return ""
    j = UI.find(ends, i)
    return UI[i:j + len(ends)]


PROMOTE = fn("_promoteLinkedImages")
ISIMG = fn("_isImage")

check("_promoteLinkedImages exists in the served SPA", bool(PROMOTE))
check("_isImage exists in the served SPA", bool(ISIMG))
check("renderAnswerBubble CALLS the promotion",
      "if (wantPreview) _promoteLinkedImages(b);" in UI)
check("the promotion runs BEFORE _inlineImages (order matters)",
      UI.find("_promoteLinkedImages(b);") < UI.find("_inlineImages(b);",
                                                        UI.find("function renderAnswerBubble")))
check("the promotion is gated on wantPreview (hyperlink stays the default)",
      "if (wantPreview) _promoteLinkedImages" in UI)

node = shutil.which("node")
if not node:
    print("\nNOTE node not found — the behavioural half cannot run here")
    print("a99c39efdcb6: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
    sys.exit(0 if all(RESULTS) else 1)

# A DOM shim only as wide as the function under test: querySelectorAll over a
# flat list of anchors, with the classList/dataset/closest surface it touches.
SHIM = r"""
class Cls {
  constructor(el){ this.el = el; }
  _set(){ return (this.el._cls || '').split(' ').filter(Boolean); }
  _put(a){ this.el._cls = a.join(' '); }
  contains(c){ return this._set().includes(c); }
  add(c){ const a = this._set(); if (!a.includes(c)) a.push(c); this._put(a); }
  remove(...cs){ this._put(this._set().filter(x => !cs.includes(x))); }
}
class A {
  constructor(href, cls){ this.href = href; this._cls = cls || ''; this.dataset = {}; this._attrs = { href }; this.onclick = null; }
  get classList(){ return new Cls(this); }
  getAttribute(n){ return this._attrs[n] === undefined ? null : this._attrs[n]; }
  removeAttribute(n){ delete this._attrs[n]; }
  // The function under test asks `closest("pre, code")` to stay out of code
  // blocks. These anchors are never inside one, so null is the honest answer.
  closest(){ return null; }
}
function root(anchors){ return { querySelectorAll: () => anchors }; }
function a(href, cls){ const x = new A(href, cls); return x; }
"""

CASES = [
    # The reported case: marked linked it, the answer asked for a preview.
    {"href": "https://images.pexels.com/photos/1/p.jpeg?auto=compress&w=1200",
     "cls": "weblink", "want": "imglink", "why": "CDN URL with a query, already <a>"},
    {"href": "https://x.test/a.png", "cls": "", "want": "imglink",
     "why": "plain image URL already linked by marked"},
    # Not an image: must stay a hyperlink.
    {"href": "https://x.test/doc.pdf", "cls": "weblink", "want": "weblink",
     "why": "a PDF must not become a thumbnail"},
    {"href": "https://x.test/page?file=a.jpg", "cls": "weblink", "want": "weblink",
     "why": "a .jpg inside a query value is not the resource"},
    # A local path is the OTHER door (linkifyNodes/anchor), never this one.
    {"href": "/home/me/shot.png", "cls": "filelink", "want": "filelink",
     "why": "local paths go through the path branch, not the URL promotion"},
]

js = SHIM + ISIMG + "\n" + PROMOTE + "\n" + r"""
const cases = %s;
const out = [];
for (const c of cases) {
  const el = a(c.href, c.cls);
  if (c.href.startsWith('/')) el.closest = () => null;
  _promoteLinkedImages(root([el]));
  out.push({cls: el._cls, href: el.href, u: el.dataset.u || null});
}
console.log(JSON.stringify(out));
""" % json.dumps([{k: v for k, v in c.items() if k != "why"} for c in CASES])

run = subprocess.run([node, "-e", js], capture_output=True, text=True, timeout=30)
if run.returncode != 0:
    check("the promotion runs under node", False, run.stderr.strip()[:400])
else:
    got = json.loads(run.stdout.strip())
    for case, res in zip(CASES, got):
        is_img = "imglink" in res["cls"]
        want_img = case["want"] == "imglink"
        extra = ""
        if want_img:
            extra = " href=%r u=%r" % (res["href"], res["u"])
        check("_promoteLinkedImages: %s" % case["why"],
              is_img is want_img, res["cls"] + extra)
        if want_img:
            check("  promoted href is neutralised and data-u carries the URL",
                  res["href"] == "#" and res["u"] == case["href"], res)

print("\nv1606: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
