#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (a requested preview must survive the turn's FINAL reply.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""980d55dc160a — a requested preview must survive the turn's FINAL reply.

The operator reported the defect three times: "l'ho vista per pochi secondi poi
sparita". Two earlier fixes made the answer RENDER a picture (query-carrying CDN
URLs, already-linked URLs). This one is about what happens at END OF TURN.

`chat.final` carries the reply the server STORED, and `_applyFinalReply` overwrote
the open bubble's `dataset.raw` with it verbatim. The streamed answer had opted in
with the marker; the stored reply need not repeat it. So the opt-in was withdrawn
by the overwrite: `_previewRequested` turned false and `_inlineImages` — which
removes `.chatimgs` on entry — took the picture down, leaving the bare link.

Measured with the SHIPPED renderer (functions extracted from webui/index.html, run
under node against a DOM shim — the approach a99c39efdcb6/e186b8742475 already use):
  first render 1 picture, re-render 1 picture, after the stored text 0.
The control (same stored text WITH the marker) keeps it, which is why the fix is to
CARRY the bubble's granted request onto the text that replaces it.

Asserted here:
  A) the regression itself: overwriting `dataset.raw` loses the picture;
  B) the fix: carrying the request keeps it;
  C) the marker never reaches the visible body;
  D) a bubble that never asked stays a hyperlink (no silent opt-in);
  E) a stored reply that already asks is left unchanged (no double marker);
  F) an empty stored reply is returned untouched.

Run: python3 tests/acceptance/980d55dc160a_preview_survives_final_reply.py
"""
import json
import os
import subprocess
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

UI_PATH = os.path.join(REPO, "webui", "index.html")
UI = _read_spa(REPO)
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    print(("PASS " if ok else "FAIL ") + name + (("  — " + detail) if detail else ""))


def grab(start, what, terminator="\n}\n"):
    i = UI.find(start)
    if i < 0:
        raise SystemExit("MISSING start: %s" % what)
    j = UI.find(terminator, i)
    if j < 0:
        raise SystemExit("MISSING end: %s" % what)
    return UI[i:j + len(terminator)]


PARTS = [
    'const PREVIEW_MARK_G = /\\[\\[\\s*(?:img|image|preview|anteprima)\\s*\\]\\]/gi;',
    'const PREVIEW_MARK = /\\[\\[\\s*(?:img|image|preview|anteprima)\\s*\\]\\]/i;',
    'const URL_RE = /https?:\\/\\/[^\\s<>"\'`)\\]]+/gi;',
    'const READABLE_RE = /(?:^|[\\s(\\[])((?:~|\\.{0,2}\\/)?[\\w.\\-]+\\/[\\w.\\-\\/]+\\.(?:pdf|md|txt|csv|json|ya?ml|xlsx?|docx?|pptx?|png|jpe?g|gif|svg|webp|html?))(?:$|[\\s),.;:!?\\]])/i;',
    grab("function _previewRequested(text)", "_previewRequested"),
    grab("function _carryPreviewRequest(prevRaw, nextRaw)", "_carryPreviewRequest"),
    grab("function _isImage(u)", "_isImage"),
    # 2026-12-09: the inline box also plays a video, and `linkifyNodes` now asks
    # `_isVideo` at its minting sites — the harness must extract it too, or a video
    # link would throw here instead of being graded.
    grab("function _isVideo(u)", "_isVideo"),
    grab("function _promoteLinkedImages(root)", "_promoteLinkedImages"),
    grab("function _inlineImages(bubble)", "_inlineImages"),
    grab("function _markdownFilePath(href)", "_markdownFilePath"),
    grab("function linkifyNodes(root, wantPreview)", "linkifyNodes"),
]

SHIM = r"""
class El {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase();
    this.children = []; this.parentNode = null;
    this.attrs = {}; this.dataset = {}; this._cls = new Set();
    this._text = "";
  }
  get nodeValue() { return this._text; }
  set nodeValue(v) { this._text = String(v == null ? "" : v); }
  get textContent() { return this.tagName === "#TEXT" ? this._text : this.children.map(c => c.textContent).join(""); }
  set textContent(v) { this.children = []; this._text = String(v == null ? "" : v); }
  get parentElement() { const p = this.parentNode; return p && p.tagName !== "#FRAGMENT" ? p : null; }
  get classList() {
    const s = this._cls;
    return { add: (...c) => c.forEach(x => s.add(x)), remove: (...c) => c.forEach(x => s.delete(x)),
             contains: c => s.has(c), toString: () => [...s].join(" ") };
  }
  get className() { return [...this._cls].join(" "); }
  set className(v) { this._cls = new Set(String(v || "").split(/\s+/).filter(Boolean)); }
  appendChild(c) {
    if (c.tagName === "#FRAGMENT") { c.children.forEach(g => { g.parentNode = this; this.children.push(g); }); return c; }
    c.parentNode = this; this.children.push(c); return c;
  }
  replaceChild(newNode, oldNode) {
    const i = this.children.indexOf(oldNode);
    if (i < 0) return oldNode;
    if (newNode.tagName === "#FRAGMENT") {
      newNode.children.forEach(g => { g.parentNode = this; });
      this.children.splice(i, 1, ...newNode.children);
    } else { newNode.parentNode = this; this.children.splice(i, 1, newNode); }
    return oldNode;
  }
  remove() { if (this.parentNode) this.parentNode.children = this.parentNode.children.filter(x => x !== this); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k] != null ? this.attrs[k] : null; }
  removeAttribute(k) { delete this.attrs[k]; }
  get href() { return this.attrs.href || ""; }
  set href(v) { this.attrs.href = String(v); }
  closest(sel) {
    const list = String(sel).split(",").map(s => s.trim());
    let n = this;
    while (n) { if (n.tagName && list.some(s => _matchTag(n, s))) return n; n = n.parentNode; }
    return null;
  }
  querySelectorAll(sel) { return _qsa(this, sel); }
  querySelector(sel) { return _qsa(this, sel)[0] || null; }
}
function _matchTag(e, sel) {
  if (sel === "a") return e.tagName === "A";
  if (sel === "pre") return e.tagName === "PRE";
  if (sel === "code") return e.tagName === "CODE";
  if (sel === "a[href]") return e.tagName === "A" && e.getAttribute("href") != null;
  if (sel === "a.imglink") return e.tagName === "A" && e.classList.contains("imglink");
  if (sel === "pre > code") return false;
  if (sel.startsWith("a[href^=")) {
    const v = sel.slice(sel.indexOf('"') + 1, sel.lastIndexOf('"'));
    return e.tagName === "A" && String(e.getAttribute("href") || "").startsWith(v);
  }
  if (sel.startsWith(".")) return e.classList.contains(sel.slice(1));
  return e.tagName === sel.toUpperCase();
}
function _desc(n, out) { for (const c of n.children || []) { out.push(c); _desc(c, out); } return out; }
function _qsa(root, sel) {
  const parts = String(sel).split(",").map(s => s.trim());
  return _desc(root, []).filter(e => parts.some(p => _matchTag(e, p)));
}
var window = globalThis;
var NodeFilter = { SHOW_TEXT: 4, FILTER_ACCEPT: 1, FILTER_REJECT: 2 };
var document = {
  createElement: t => new El(t),
  createTextNode: t => { const e = new El("#text"); e.nodeValue = t; return e; },
  createDocumentFragment: () => new El("#fragment"),
  createTreeWalker(root, what, filter) {
    const nodes = _desc(root, []).filter(e => e.tagName === "#TEXT");
    let i = 0;
    return {
      nextNode() {
        while (i < nodes.length) {
          const n = nodes[i++];
          if (filter && filter.acceptNode(n) === NodeFilter.FILTER_REJECT) continue;
          return n;
        }
        return null;
      }
    };
  }
};
var _previewAll = false;
function esc(s) { return String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;"); }
function _rawUrl(u) { return "/api/fs/raw?path=" + encodeURIComponent(u); }
function showImage() {}
function openInEditor() {}
function _readable() { return false; }
function _resolveCitations() {}
function decorateHtmlPreviews() {}
function _chatSearchScheduleRefresh() {}
"""

RENDER = r"""
function _mdToHtmlShim(text) {
  const html = String(text == null ? "" : text)
    .replace(/!\[([^\]]*)\]\(([^)]+)\)/g, '<a href="$2">$2</a>');
  const root = new El("div");
  const re = /<a href="([^"]+)">([^<]*)<\/a>/g;
  let last = 0, m;
  while ((m = re.exec(html))) {
    if (m.index > last) { const t = new El("#text"); t.nodeValue = html.slice(last, m.index); root.appendChild(t); }
    const a = new El("a"); a.setAttribute("href", m[1]); a.textContent = m[2]; root.appendChild(a);
    last = re.lastIndex;
  }
  if (last < html.length) { const t = new El("#text"); t.nodeValue = html.slice(last); root.appendChild(t); }
  return root;
}
// the body of renderAnswerBubble, with the shim's parse in place of mdToHtml
function _render(b) {
  if (!b) return;
  const wantPreview = _previewRequested(b.dataset.raw || "");
  const body = wantPreview ? (b.dataset.raw || "").replace(PREVIEW_MARK_G, "") : (b.dataset.raw || "");
  const parsed = _mdToHtmlShim(body);
  b.children = []; parsed.children.forEach(c => b.appendChild(c));
  if (wantPreview) _promoteLinkedImages(b);
  linkifyNodes(b, wantPreview);
  _inlineImages(b);
  b._body = body;
}
"""

SCEN = r"""
const U = "https://cdn.example.com/photo.jpeg?auto=compress&w=1200";
const streamed = "Ecco il risultato.\n\n![" + U + "](" + U + ")\n\n[[preview]]";
const stored   = "Ecco il risultato.\n\n![" + U + "](" + U + ")";
const imgs = b => _qsa(b, ".chatimgs").length;
const out = {};

// A) the regression: overwrite the source of truth verbatim (the old code)
let a = new El("div");
a.dataset.raw = streamed; _render(a); const a1 = imgs(a);
_render(a); const a2 = imgs(a);
a.dataset.raw = stored; _render(a); const a3 = imgs(a);
out.regression = { first: a1, rerender: a2, afterFinal: a3 };

// B) the fix: carry the granted request onto the stored text
let b = new El("div");
b.dataset.raw = streamed; _render(b); const b1 = imgs(b);
b.dataset.raw = _carryPreviewRequest(b.dataset.raw, stored); _render(b); const b2 = imgs(b);
_render(b); const b3 = imgs(b);
out.fixed = { first: b1, afterFinal: b2, rerenderAfterFinal: b3,
             rawCarriesMarker: PREVIEW_MARK.test(b.dataset.raw || ""),
             bodyHasMarker: /\[\[\s*preview\s*\]\]/i.test(b._body || "") };

// D) a bubble that never asked must NOT gain a preview
let d = new El("div");
d.dataset.raw = stored; _render(d); const d1 = imgs(d);
d.dataset.raw = _carryPreviewRequest(d.dataset.raw, stored); _render(d); const d2 = imgs(d);
out.noOptIn = { first: d1, afterFinal: d2, rawHasMarker: PREVIEW_MARK.test(d.dataset.raw || "") };

// E) a stored reply that already asks is left untouched
const once = _carryPreviewRequest(streamed, streamed);
out.alreadyAsks = { text: once, marks: (once.match(/\[\[\s*preview\s*\]\]/gi) || []).length };

// F) an empty stored reply is returned as is
out.empty = { value: _carryPreviewRequest(streamed, ""), unchanged: _carryPreviewRequest(streamed, "") === "" };

// G) the session-wide switch needs no carry
_previewAll = true;
let g = new El("div");
g.dataset.raw = stored; _render(g);
out.sessionWide = { imgs: imgs(g) };
_previewAll = false;

console.log(JSON.stringify(out, null, 2));
"""

src = "\n".join(PARTS) + "\n" + SHIM + "\n" + RENDER + "\n" + SCEN
with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as fh:
    fh.write(src)
    path = fh.name
try:
    r = subprocess.run(["node", path], capture_output=True, text=True, timeout=120)
finally:
    os.unlink(path)

if r.returncode:
    print("node failed:\n" + (r.stderr or "")[:2000])
    sys.exit(1)

M = json.loads(r.stdout)

check("A the overwrite loses the picture (the operator's report)",
      M["regression"]["first"] == 1 and M["regression"]["rerender"] == 1
      and M["regression"]["afterFinal"] == 0,
      "first=%(first)s rerender=%(rerender)s afterFinal=%(afterFinal)s" % M["regression"])

check("B carrying the request keeps the picture",
      M["fixed"]["first"] == 1 and M["fixed"]["afterFinal"] == 1,
      "first=%(first)s afterFinal=%(afterFinal)s" % M["fixed"])

check("B2 it survives a render AFTER the final text too",
      M["fixed"]["rerenderAfterFinal"] == 1,
      "rerenderAfterFinal=%s" % M["fixed"]["rerenderAfterFinal"])

check("C the marker stays out of the visible body",
      M["fixed"]["rawCarriesMarker"] and not M["fixed"]["bodyHasMarker"],
      "raw=%s body=%s" % (M["fixed"]["rawCarriesMarker"], M["fixed"]["bodyHasMarker"]))

check("D a bubble that never asked gains no preview",
      M["noOptIn"]["first"] == 0 and M["noOptIn"]["afterFinal"] == 0
      and not M["noOptIn"]["rawHasMarker"],
      "first=%(first)s afterFinal=%(afterFinal)s raw=%(_raw)s" % {
          "first": M["noOptIn"]["first"], "afterFinal": M["noOptIn"]["afterFinal"],
          "_raw": M["noOptIn"]["rawHasMarker"]})

check("E a reply that already asks is not double-marked",
      M["alreadyAsks"]["marks"] == 1,
      "marks=%s" % M["alreadyAsks"]["marks"])

check("F an empty stored reply is returned untouched",
      M["empty"]["unchanged"] is True, "value=%r" % (M["empty"]["value"],))

check("G the session-wide switch needs no carry",
      M["sessionWide"]["imgs"] == 1, "imgs=%s" % M["sessionWide"]["imgs"])

bad = [n for n, ok, _ in RESULTS if not ok]
print("\n%d/%d PASS" % (len(RESULTS) - len(bad), len(RESULTS)))
if bad:
    print("FAILED: " + "; ".join(bad))
    sys.exit(1)
