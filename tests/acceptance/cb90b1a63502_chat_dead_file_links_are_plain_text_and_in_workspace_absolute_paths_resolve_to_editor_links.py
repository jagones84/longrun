#!/usr/bin/env python3
"""cb90b1a63502 — dead file links are plain text; in-workspace absolute paths
resolve to working editor links (2026-12-28).

Operator screenshot: chat rendered `ROLE.md (not found: ROLE.md)` as a clickable
dead link, and an absolute in-workspace path stayed plain instead of opening in
the editor. Root cause: `linkifyNodes` minted a live `.filelink` for every
readable-looking token with NO existence check (21-diff-markdown.js), degrading
it only after a failed click; and `SparkEditor.open` dropped its return value
(editor.js), so even a successful open reported failure.

Contract locked here:
  backend  GET /api/fs/resolve (fs_resolve):
    B1 existing workspace-relative file  -> ok, path == the relative path
    A1 nonexistent bare filename         -> not ok (never a link)
    C1 absolute path INSIDE the workspace -> ok, path == workspace-relative
    D1 absolute path OUTSIDE the roots    -> not ok (plain text)
    E1 a denied file (.env)               -> not ok even though it exists
  frontend linkifyNodes (real extracted JS, headless DOM shim):
    (a) bare nonexistent ROLE.md   -> NO anchor, text intact, no "(not found" suffix
    (b) existing relative docs/guide.md:12 -> .filelink, click opens docs/guide.md
    (c) absolute in-workspace path -> .filelink with the RELATIVE path, click opens it
    (d) absolute outside-workspace -> NO anchor, text intact

Run: python3 tests/acceptance/cb90b1a63502_chat_dead_file_links_are_plain_text_and_in_workspace_absolute_paths_resolve_to_editor_links.py
"""
import json
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


# ---------------------------------------------------------------- backend --
TMP = tempfile.mkdtemp(prefix="sf-cb90-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR",
           "GRAPH_DIR", "ROLES_DIR", "COSTS_DIR", "THREADS_DIR", "SUBAGENT_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

WS_A = os.path.join(TMP, "ws-a")
BROWSE = os.path.join(TMP, "browse")
OUTSIDE = os.path.join(TMP, "outside")
for _d in (WS_A, BROWSE, OUTSIDE, os.path.join(WS_A, "docs")):
    os.makedirs(_d, exist_ok=True)
os.environ["LONGRUN_BROWSE_ROOTS"] = BROWSE
with open(os.path.join(WS_A, "README.md"), "w", encoding="utf-8") as _f:
    _f.write("readme\n")
with open(os.path.join(WS_A, "docs", "guide.md"), "w", encoding="utf-8") as _f:
    _f.write("guide\n")
with open(os.path.join(WS_A, ".env"), "w", encoding="utf-8") as _f:
    _f.write("TOKEN=x\n")
with open(os.path.join(OUTSIDE, "secret.txt"), "w", encoding="utf-8") as _f:
    _f.write("secret\n")

from longrun.core import api_v02 as A  # noqa: E402
from longrun.memory import stores as S  # noqa: E402
from longrun.util.fswrite import write_json  # noqa: E402

write_json(os.path.join(S.SESSIONS_DIR, "sessA.json"),
           {"id": "sessA", "workspace": WS_A, "messages": [], "created": 1})

check("backend fs_resolve exists (GET /api/fs/resolve)", hasattr(A, "fs_resolve"))
if hasattr(A, "fs_resolve"):
    _r = A.fs_resolve({"path": "docs/guide.md", "session": "sessA"})
    check("B1 existing relative file resolves to itself", _r.get("ok") and _r.get("path") == "docs/guide.md", _r)
    _r = A.fs_resolve({"path": "ROLE.md", "session": "sessA"})
    check("A1 nonexistent bare ROLE.md does not resolve", not _r.get("ok"), _r)
    _r = A.fs_resolve({"path": os.path.join(WS_A, "README.md"), "session": "sessA"})
    check("C1 absolute in-workspace path normalises to relative",
          _r.get("ok") and _r.get("path") == "README.md", _r)
    _r = A.fs_resolve({"path": os.path.join(OUTSIDE, "secret.txt"), "session": "sessA"})
    check("D1 absolute outside-workspace path does not resolve", not _r.get("ok"), _r)
    _r = A.fs_resolve({"path": ".env", "session": "sessA"})
    check("E1 denied file does not resolve", not _r.get("ok"), _r)
    _r = A.fs_resolve({"path": "docs/guide.md:12", "session": "sessA"})
    check("F1 :line suffix resolves to the file", _r.get("ok") and _r.get("path") == "docs/guide.md", _r)

# --------------------------------------------------------------- frontend --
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
var sessionId = "sessA";
window.SparkEditor = {
  open: async (p, opts) => { _editorCalls.push(p); return _editorResult; },
};
// the fake /api/fs/resolve: the workspace holds README.md + docs/guide.md only
var _fakeFs = {
  "README.md": "README.md",
  "/ws-a/README.md": "README.md",
  "docs/guide.md": "docs/guide.md",
};
async function api(method, path, body) {
  const m = String(path).match(/[?&]path=([^&]*)/);
  const p = m ? decodeURIComponent(m[1]) : "";
  const hit = Object.prototype.hasOwnProperty.call(_fakeFs, p) ? _fakeFs[p] : null;
  return hit ? { ok: true, path: hit } : { ok: false, error: "not found: " + p };
}
"""

SCEN = r"""
const out = {};
const tick = () => new Promise(r => setTimeout(r, 0));
const ev = () => ({ preventDefault() {} });
async function flush() { await tick(); await tick(); }
function textBubble(text) {
  const root = new El("div");
  const t = new El("#text"); t.nodeValue = text;
  root.appendChild(t);
  return root;
}
function anchorBubble(href, text) {
  const root = new El("div");
  const a = new El("a"); a.setAttribute("href", href); a.textContent = text;
  root.appendChild(a);
  return root;
}
async function click(a) {
  if (!a || !a.onclick) return null;
  const r = a.onclick(ev());
  if (r && typeof r.then === "function") await r;
  return true;
}

// (a) bare nonexistent ROLE.md -> plain text, no anchor, no "(not found" suffix
_editorCalls = [];
let ba = textBubble("see ROLE.md for the role");
linkifyNodes(ba, false); await flush();
out.a = { anchors: _qsa(ba, "a").length, filelinks: _qsa(ba, "a.filelink").length,
          text: ba.textContent };

// (b) existing relative file with :line -> editor link, click opens the file
_editorResult = true; _editorCalls = [];
let bb = textBubble("read docs/guide.md:12 first");
linkifyNodes(bb, false); await flush();
const lb = _qsa(bb, "a.filelink")[0] || null;
await click(lb);
out.b = { filelinks: _qsa(bb, "a.filelink").length, p: lb ? lb.dataset.p : null,
          calls: _editorCalls.slice(), text: bb.textContent };

// (c) absolute in-workspace path -> normalised relative editor link
_editorResult = true; _editorCalls = [];
let bc = textBubble("open /ws-a/README.md now");
linkifyNodes(bc, false); await flush();
const lc = _qsa(bc, "a.filelink")[0] || null;
await click(lc);
out.c = { filelinks: _qsa(bc, "a.filelink").length, p: lc ? lc.dataset.p : null,
          calls: _editorCalls.slice() };

// (d) absolute outside-workspace path -> plain text
let bd = textBubble("open /outside/secret.txt now");
linkifyNodes(bd, false); await flush();
out.d = { anchors: _qsa(bd, "a").length, filelinks: _qsa(bd, "a.filelink").length,
          text: bd.textContent };

// (e) file:// markdown anchor to an in-workspace file -> relative editor link
_editorResult = true; _editorCalls = [];
let be = anchorBubble("file:///ws-a/README.md", "the readme");
linkifyNodes(be, false); await flush();
const le = _qsa(be, "a.filelink")[0] || null;
await click(le);
out.e = { filelinks: _qsa(be, "a.filelink").length, p: le ? le.dataset.p : null,
          calls: _editorCalls.slice() };

// (f) a click whose open fails (file deleted after render) demotes to plain
// text — never a "(not found: ...)" suffix on a live-looking link
_editorResult = false; _editorCalls = [];
let bf = textBubble("read docs/guide.md please");
linkifyNodes(bf, false); await flush();
const lf = _qsa(bf, "a.filelink")[0] || null;
await click(lf); await flush();
out.f = { wasLink: !!lf, anchorsAfter: _qsa(bf, "a").length,
          filelinksAfter: _qsa(bf, "a.filelink").length, text: bf.textContent };

console.log(JSON.stringify(out, null, 2));
"""

src = "\n".join(PARTS) + "\n" + SHIM + "\n" + SCEN
with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as fh:
    fh.write(src)
    _jspath = fh.name
try:
    r = subprocess.run(["node", _jspath], capture_output=True, text=True, timeout=120)
finally:
    os.unlink(_jspath)

if r.returncode:
    print("node failed:\n" + (r.stderr or "")[:3000])
    check("headless JS scenario runs", False)
else:
    M = json.loads(r.stdout)
    check("(a) nonexistent bare ROLE.md is plain text (no anchor, no suffix)",
          M["a"]["anchors"] == 0 and M["a"]["filelinks"] == 0
          and "ROLE.md" in M["a"]["text"] and "not found" not in M["a"]["text"], M["a"])
    check("(b) existing relative docs/guide.md:12 is an editor link opening the file",
          M["b"]["filelinks"] == 1 and M["b"]["p"] == "docs/guide.md"
          and M["b"]["calls"] == ["docs/guide.md"], M["b"])
    check("(c) absolute in-workspace path normalises to the relative editor link",
          M["c"]["filelinks"] == 1 and M["c"]["p"] == "README.md"
          and M["c"]["calls"] == ["README.md"], M["c"])
    check("(d) absolute outside-workspace path is plain text",
          M["d"]["anchors"] == 0 and M["d"]["filelinks"] == 0
          and "/outside/secret.txt" in M["d"]["text"], M["d"])
    check("(e) file:// anchor to an in-workspace file becomes the relative editor link",
          M["e"]["filelinks"] == 1 and M["e"]["p"] == "README.md"
          and M["e"]["calls"] == ["README.md"], M["e"])
    check("(f) failed click demotes to plain text with no '(not found' suffix",
          M["f"]["wasLink"] and M["f"]["anchorsAfter"] == 0
          and "not found" not in M["f"]["text"] and "docs/guide.md" in M["f"]["text"], M["f"])

print("---")
ok = sum(RESULTS)
print("%d/%d PASS" % (ok, len(RESULTS)))
sys.exit(0 if ok == len(RESULTS) else 1)
