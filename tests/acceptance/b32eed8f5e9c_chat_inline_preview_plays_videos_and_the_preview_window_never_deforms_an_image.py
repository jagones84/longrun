#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (chat preview: videos PLAY inline, and the preview window never deforms.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""b32eed8f5e9c — chat preview: videos PLAY inline, and the preview window never deforms.

Operator, 2026-12-09: *"the preview is deformed image and i want capable also of
previewing videos in chat please fix"*. Two defects, two homes:

  A) DEFORMED IMAGE — the dedicated preview window (7d9d1e9cb947). `.pv-body` is a
     flex COLUMN with `align-items: stretch`, so a replaced child (`img.pv-img`,
     `video`) had its WIDTH stretched to the whole body while `max-height: 100%`
     capped the height: a portrait picture came out squashed wide. The fix opts OUT
     of the cross-axis stretch (`align-self: center`) so the element keeps its own
     aspect ratio. The image lightbox (`#imgView`, also a flex column) gets the same.
  B) VIDEO IN CHAT — the inline box only knew `<img>`. It now asks `_isVideo` at the
     two minting sites, tags the anchor (`dataset.k = "video"`), and the SAME builder
     renders `<video controls>` for it (the backend already serves video/* on
     `/api/fs/raw`).

A runs for real under node (the shipped `_isVideo` + the shipped `_inlineImages`);
the CSS half is a static pin on the style asset, because a pin cannot measure a box.

Run: python3 tests/acceptance/b32eed8f5e9c_chat_inline_preview_plays_videos_and_the_preview_window_never_deforms_an_image.py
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
    with _io.open(os.path.join(_root, "webui", "index.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    _refs = re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html)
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


UI = _read_spa(REPO)
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


def fn(name, end="\n}\n"):
    i = UI.find("function %s(" % name)
    if i < 0:
        return ""
    j = UI.find(end, i)
    return UI[i:j + len(end)] if j > 0 else ""


ISVIDEO = fn("_isVideo")
INLINE = fn("_inlineImages")
check("the shipped _isVideo exists", bool(ISVIDEO))
check("the shipped _inlineImages exists", bool(INLINE))

# --- A. the deformity fix: no cross-axis stretch for a replaced media child ---------
check("the preview window's image is centred (opts out of the flex stretch)",
      re.search(r"\.pv-body img\.pv-img \{[^}]*align-self: center", UI) is not None
      and re.search(r"\.pv-body img\.pv-img \{[^}]*object-fit: contain", UI) is not None)
check("the preview window's video/audio is centred too (never deformed)",
      re.search(r"\.pv-body video, \.pv-body audio \{[^}]*align-self: center", UI) is not None)
check("the image lightbox is centred as well (#imgView is a flex column)",
      re.search(r"#imgView img \{[^}]*align-self: center", UI) is not None)

# --- B. the inline box serves BOTH media (one builder, one size rule) ---------------
check("the inline size rule covers img AND video (one selector list)",
      ".chatimg img, .chatimg video, .bubble img {" in UI)
check("a markdown image in a bubble gets the SAME cap (never squashed to the bubble width)",
      # measured before the fix: `object-fit: fill`, `max-height: none` on a bare
      # `![alt](url)` image, i.e. an image stretched to the bubble. One rule, all doors.
      re.search(r"\.chatimg img, \.chatimg video, \.bubble img \{[^}]*max-height: 260px", UI)
      is not None
      and re.search(r"\.chatimg img, \.chatimg video, \.bubble img \{[^}]*object-fit: contain", UI)
      is not None)
check("a video link is MINTED with its kind at the URL site",
      'else if (_isVideo(u) && wantPreview) { a.href = "#"; a.className = "imglink"; a.dataset.u = u; a.dataset.k = "video"; }' in UI)
check("a video PATH is minted with its kind too",
      'else if (_isVideo(p) && wantPreview) { a.className = "imglink"; a.dataset.u = p; a.dataset.k = "video"; }' in UI)
check("the anchor of a video opens the preview window, an image keeps the lightbox",
      'if (a.dataset.k === "video") { openPreview(a.dataset.u); return; }' in UI
      and "showImage(_rawUrl(a.dataset.u))" in UI)

node = shutil.which("node")
if not node:
    print("\nNOTE node not found — the behavioural half cannot run here")
    print("b32eed8f5e9c: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
    sys.exit(0 if all(RESULTS) else 1)

# --- B1. _isVideo over a table of extensions ----------------------------------------
CASES = [
    ("/ws/out/clip.mp4", True, "local mp4 (the ComfyUI artefact)"),
    ("out/clip.webm", True, "relative webm"),
    ("clip.mov", True, "bare .mov"),
    ("https://cdn.test/a.mp4?token=1#t=2", True, "query + fragment after the extension"),
    ("shot.png", False, "a picture is not a video"),
    ("report.pdf", False, "a document is not a video"),
    ("page?file=clip.mp4", False, "a .mp4 inside a query value is not the resource"),
    ("", False, "empty"),
]
js = ISVIDEO + "\nconst cases=" + json.dumps([c[0] for c in CASES]) + ";" \
     "\nconsole.log(JSON.stringify(cases.map(_isVideo)));"
out = subprocess.run([node, "-e", js], capture_output=True, text=True, timeout=30)
if out.returncode != 0:
    check("_isVideo runs under node", False, out.stderr.strip()[:300])
else:
    got = json.loads(out.stdout.strip())
    for (url, expected, why), g in zip(CASES, got):
        check("_isVideo(%r) is %s — %s" % (url, expected, why), bool(g) is expected)

# --- B2. the real builder: a video anchor becomes <video controls>, an image <img> ---
SHIM = r"""
class Cls {
  constructor(el){ this.el = el; this.s = new Set(String(el._cls || '').split(' ').filter(Boolean)); }
  add(...c){ c.forEach(x => this.s.add(x)); }
  remove(...c){ c.forEach(x => this.s.delete(x)); }
  contains(c){ return this.s.has(c); }
  toString(){ return [...this.s].join(' '); }
}
class El {
  constructor(tag){ this.tag = String(tag).toLowerCase(); this.children = []; this.parentNode = null;
    this.dataset = {}; this._cls = ''; this._text = ''; }
  get classList(){ return new Cls(this); }
  get className(){ return this._cls; }
  set className(v){ this._cls = String(v || ''); }
  get textContent(){ return this._text; }
  set textContent(v){ this._text = String(v == null ? '' : v); }
  appendChild(c){ c.parentNode = this; this.children.push(c); return c; }
  remove(){ if (this.parentNode) this.parentNode.children = this.parentNode.children.filter(x => x !== this); }
  querySelectorAll(sel){
    const want = String(sel).trim();
    const out = []; const walk = n => (n.children || []).forEach(c => { out.push(c); walk(c); });
    walk(this);
    if (want === 'a.imglink') return out.filter(e => e.tag === 'a' && this._has(e, 'imglink'));
    if (want === '.chatimgs') return out.filter(e => this._has(e, 'chatimgs'));
    return out;
  }
  _has(e, c){ return String(e.className || '').split(/\s+/).filter(Boolean).includes(c); }
}
function document_shim(){ return { createElement: t => new El(t) }; }
var document = document_shim();
function _rawUrl(u){ return '/api/fs/raw?path=' + encodeURIComponent(u); }
var opened = [];
function showImage(u){ opened.push(['img', u]); }
"""
DRIVE = r"""
const b = new El('div');
const aImg = new El('a'); aImg.className = 'imglink'; aImg.dataset.u = 'shot.png';
const aVid = new El('a'); aVid.className = 'imglink'; aVid.dataset.u = 'clip.mp4'; aVid.dataset.k = 'video';
b.children.push(aImg, aVid);
_inlineImages(b);
const boxes = b.children.filter(e => String(e.className) === 'chatimgs');
const box = boxes[0];
const cells = box ? box.children : [];
const media = [];
for (const c of cells) for (const m of c.children) media.push({tag: m.tag, controls: !!m.controls, src: m.src});
console.log(JSON.stringify({boxes: boxes.length, media}));
"""

src = SHIM + "\n" + INLINE + "\n" + DRIVE
r = subprocess.run([node, "-e", src], capture_output=True, text=True, timeout=30)
if r.returncode != 0:
    check("_inlineImages runs under node", False, r.stderr.strip()[:400])
else:
    d = json.loads(r.stdout.strip())
    check("one inline box is built for the two media", d["boxes"] == 1, d)
    tags = sorted(m["tag"] for m in d["media"])
    check("the picture makes an <img> and the video makes a <video>",
          tags == ["img", "video"], d)
    vid = [m for m in d["media"] if m["tag"] == "video"]
    check("the inline video carries native controls",
          len(vid) == 1 and vid[0]["controls"] is True, d)
    check("the inline video points at the raw-bytes route of its own path",
          len(vid) == 1 and vid[0]["src"].endswith("clip.mp4")
          and vid[0]["src"].startswith("/api/fs/raw?path="), d)

print("\nb32eed8f5e9c: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
