#!/usr/bin/env python3
"""487cfb4e2df5 — chat file:// markdown links open in editor; dead filelinks are marked.

WHY: agents emit `[x](file:///abs/path)` markdown links and bare readable paths.
`_markdownFilePath` rejected every scheme, so file:// links stayed dead browser
links; and the `.filelink` click fired `openInEditor` fire-and-forget, so a path
that does not exist (other workspace / bogus agent link) looked live and died
silently. This pin runs the REAL extracted JS headlessly (the 980d55dc160a lane):
file:// decodes to a plain path, http(s)/other schemes stay rejected, openFile
returns SparkEditor.open's boolean, and a failed click marks the anchor dead
(`filelink-dead` + `not found: <path>`) instead of leaving a live-looking link.

Run: python3 tests/acceptance/487cfb4e2df5_chat_file_markdown_links_open_in_editor_and_dead_filelinks_are_marked_not_found.py
"""
import json
import os
import re
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


MD = _read("webui/assets/app/21-diff-markdown.js")
KD = _read("webui/assets/app/19-knowledge-docs.js")
UI = MD + "\n" + KD


def grab(start, what, terminator="\n}\n"):
    i = UI.find(start)
    if i < 0:
        raise SystemExit("MISSING start: %s" % what)
    j = UI.find(terminator, i)
    if j < 0:
        raise SystemExit("MISSING end: %s" % what)
    return UI[i:j + len(terminator)]


def grab_const(name):
    i = MD.find("const %s =" % name)
    if i < 0:
        raise SystemExit("MISSING const: %s" % name)
    j = MD.find(";\n", i)
    if j < 0:
        raise SystemExit("MISSING const end: %s" % name)
    return MD[i:j + 2]


PARTS = [
    grab_const("READABLE_EXT"),
    grab_const("READABLE_BARE_EXT"),
    grab_const("READABLE_RE"),
    grab_const("READABLE_END_RE"),
    grab_const("URL_RE"),
    grab("function _readable(p)", "_readable"),
    grab("function _isImage(u)", "_isImage"),
    grab("function _isVideo(u)", "_isVideo"),
    grab("function _markdownFilePath(href)", "_markdownFilePath"),
    grab("async function openInEditor(path, opts)", "openInEditor"),
    grab("async function openFile(path, opts)", "openFile"),
    grab("function linkifyNodes(root, wantPreview)", "linkifyNodes"),
]

SHIM = r"""
class El {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase();
    this.children = []; this.parentNode = null;
    this.attrs = {}; this.dataset = {}; this._cls = new Set();
    this._text = ""; this.title = "";
  }
  get nodeValue() { return this._text; }
  set nodeValue(v) { this._text = String(v == null ? "" : v); }
  get textContent() { return this.tagName === "#TEXT" ? this._text : this._text + this.children.map(c => c.textContent).join(""); }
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
  if (sel === "a.filelink") return e.tagName === "A" && e.classList.contains("filelink");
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
function esc(s) { return String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;"); }
function _rawUrl(u) { return "/api/fs/raw?path=" + encodeURIComponent(u); }
function showImage() {}
function openPreview() {}
function openPanel() {}
function toast() {}
var _openFile = null;
var _editorResult = true;
var _editorCalls = [];
window.SparkEditor = {
  open: async (p, opts) => { _editorCalls.push(p); return _editorResult; },
};
"""

SCEN = r"""
const out = {};

// _markdownFilePath: file:// accepted + decoded, other schemes rejected
out.mfp = {
  triple: _markdownFilePath("file:///home/me/proj/README.md"),
  localhost: _markdownFilePath("file://localhost/home/me/proj/README.md"),
  pct: _markdownFilePath("file:///home/me/my%20file.md"),
  host: _markdownFilePath("file://example.com/home/me/README.md"),
  http: _markdownFilePath("https://example.com/README.md"),
  plain: _markdownFilePath("/home/me/proj/README.md"),
  frag: _markdownFilePath("#section"),
  mailto: _markdownFilePath("mailto:a@b.c"),
};

function bubbleWith(href, text) {
  const root = new El("div");
  const a = new El("a"); a.setAttribute("href", href); a.textContent = text;
  root.appendChild(a);
  return root;
}
const ev = () => ({ preventDefault() {} });

// a file:// markdown link becomes a .filelink carrying the plain path
_editorResult = true; _editorCalls = [];
let b1 = bubbleWith("file:///home/me/proj/README.md", "the readme");
linkifyNodes(b1, false);
const l1 = _qsa(b1, "a.filelink")[0] || null;
out.fileUrlLink = { isFilelink: !!l1, p: l1 ? l1.dataset.p : null,
                    href: l1 ? l1.getAttribute("href") : null };

// success path: click opens, anchor stays a live filelink
let clickOk = null;
if (l1) { const r = l1.onclick(ev()); clickOk = (r && typeof r.then === "function") ? await r : r; }
out.success = { calls: _editorCalls.slice(), stillFilelink: l1 ? l1.classList.contains("filelink") : null,
                dead: l1 ? l1.classList.contains("filelink-dead") : null, text: l1 ? l1.textContent : null };

// failure path: click on a bogus path marks the anchor dead, visibly
_editorResult = false; _editorCalls = [];
let b2 = bubbleWith("file:///home/me/gone.md", "gone.md");
linkifyNodes(b2, false);
const l2 = _qsa(b2, "a.filelink")[0] || null;
if (l2) { const r = l2.onclick(ev()); if (r && typeof r.then === "function") await r; }
out.failure = { calls: _editorCalls.slice(),
                dead: l2 ? l2.classList.contains("filelink-dead") : null,
                filelink: l2 ? l2.classList.contains("filelink") : null,
                title: l2 ? l2.title : null, text: l2 ? l2.textContent : null,
                href: l2 ? l2.getAttribute("href") : null };

// openFile returns the editor boolean (no editor -> false)
_editorResult = true;
out.openFileOk = !!(await openFile("/home/me/proj/README.md"));
_editorResult = false;
out.openFileFail = !!(await openFile("/home/me/gone.md"));
out.openInEditorFail = !!(await openInEditor("/home/me/gone.md"));

console.log(JSON.stringify(out, null, 2));
"""

src = "\n".join(PARTS) + "\n" + SHIM + "\n" + SCEN
with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as fh:
    fh.write(src)
    path = fh.name
try:
    r = subprocess.run(["node", path], capture_output=True, text=True, timeout=120)
finally:
    os.unlink(path)

if r.returncode:
    print("node failed:\n" + (r.stderr or "")[:3000])
    sys.exit(1)

M = json.loads(r.stdout)

check("file:///abs decodes to the plain path",
      M["mfp"]["triple"] == "/home/me/proj/README.md", M["mfp"])
check("file://localhost/abs decodes to the plain path",
      M["mfp"]["localhost"] == "/home/me/proj/README.md", M["mfp"])
check("file:// percent-encoding is decoded",
      M["mfp"]["pct"] == "/home/me/my file.md", M["mfp"])
check("file:// with a foreign host stays rejected",
      M["mfp"]["host"] == "", M["mfp"])
check("http(s) and other schemes stay rejected",
      M["mfp"]["http"] == "" and M["mfp"]["mailto"] == "" and M["mfp"]["frag"] == "", M["mfp"])
check("plain absolute paths still resolve",
      M["mfp"]["plain"] == "/home/me/proj/README.md", M["mfp"])
check("a file:// markdown anchor becomes a .filelink with the plain path",
      M["fileUrlLink"]["isFilelink"] and M["fileUrlLink"]["p"] == "/home/me/proj/README.md"
      and M["fileUrlLink"]["href"] == "#", M["fileUrlLink"])
check("successful click opens in the editor and stays a live filelink",
      M["success"]["calls"] == ["/home/me/proj/README.md"]
      and M["success"]["stillFilelink"] is True and M["success"]["dead"] is False
      and "not found" not in (M["success"]["text"] or ""), M["success"])
check("failed click marks the anchor dead + visible 'not found: <path>'",
      M["failure"]["calls"] == ["/home/me/gone.md"]
      and M["failure"]["dead"] is True and M["failure"]["filelink"] is False
      and M["failure"]["title"] == "not found: /home/me/gone.md"
      and "not found: /home/me/gone.md" in (M["failure"]["text"] or "")
      and M["failure"]["href"] is None, M["failure"])
check("openFile returns the SparkEditor.open result",
      M["openFileOk"] is True and M["openFileFail"] is False
      and M["openInEditorFail"] is False,
      {k: M[k] for k in ("openFileOk", "openFileFail", "openInEditorFail")})

bad = [n for n, ok, _ in RESULTS if not ok]
print("\n%d/%d PASS" % (len(RESULTS) - len(bad), len(RESULTS)))
if bad:
    print("FAILED: " + "; ".join(bad))
    sys.exit(1)
