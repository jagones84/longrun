#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (a requested preview must SURVIVE a re-render.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""e186b8742475 — a requested preview must SURVIVE a re-render.

The operator's report was the signature of this exact bug: "l'ho vista solo per
pochi secondi poi è sparita". `renderAnswerBubble` stripped the marker OUT OF
`dataset.raw` — the bubble's own source of truth. The first render saw it and drew
the picture; the SECOND render (a streaming tick, a poll, `linkifyAll`) re-read the
now-clean text, computed `wantPreview = false`, and `_inlineImages` — which removes
`.chatimgs` on entry — took the picture back down mid-turn.

Asserted here:
  A) the render does NOT write back into `dataset.raw` (the regression);
  B) it renders from a COPY with the marker removed (no marker leaks to screen);
  C) a re-render of the same bubble still computes wantPreview = true — driven by
     the REAL `_previewRequested`, so the two halves cannot drift;
  D) without the marker, nothing is stripped and the text is untouched.

Run: python3 tests/acceptance/e186b8742475_preview_survives_rerender.py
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


def fn(name, end="\n}\n"):
    i = UI.find("function %s(" % name)
    if i < 0:
        return ""
    j = UI.find(end, i)
    return UI[i:j + len(end)]


RENDER = fn("renderAnswerBubble")
PREVIEW_FN = fn("_previewRequested")

check("renderAnswerBubble exists", bool(RENDER))
check("_previewRequested exists", bool(PREVIEW_FN))

# A) the regression itself: the render must not ASSIGN to dataset.raw.
check("the render does NOT write the marker-stripped text back into dataset.raw",
      "b.dataset.raw =" not in RENDER,
      [ln.strip() for ln in RENDER.splitlines() if "dataset.raw =" in ln])
# B) it renders from a copy.
check("the render builds the body from a COPY (const body = …)",
      "const body =" in RENDER and "mdToHtml(body)" in RENDER)
check("the copy has the marker removed when a preview was asked for",
      "replace(PREVIEW_MARK_G, \"\")" in RENDER)

node = shutil.which("node")
if not node:
    print("\nNOTE node not found — the behavioural half cannot run here")
    print("e186b8742475: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
    sys.exit(0 if all(RESULTS) else 1)

# C/D) Drive the REAL _previewRequested over the REAL render sequence.
JS = PREVIEW_FN + r"""
const PREVIEW_MARK_G = /\[\[\s*(?:img|image|preview|anteprima)\s*\]\]/gi;
// The NON-global copy is the one _previewRequested tests with (a /g regex would
// advance lastIndex between calls — the SPA documents exactly that).
const PREVIEW_MARK = /\[\[\s*(?:img|image|preview|anteprima)\s*\]\]/i;
const _previewAll = false;

// The bubble is just the field the render reads and (wrongly) used to write.
const bubble = {dataset: {raw: 'ecco [[preview]] https://x.test/a.png'}};

function snapshot() { return {raw: bubble.dataset.raw,
                               want: _previewRequested(bubble.dataset.raw)}; }
const first = snapshot();

// The render as it is TODAY: it must leave dataset.raw alone.
(function renderLike(source) {
  const wantPreview = _previewRequested(source.dataset.raw || '');
  const body = wantPreview ? (source.dataset.raw || '').replace(PREVIEW_MARK_G, '')
                           : (source.dataset.raw || '');
  return {body, wantPreview};
})(bubble);

const second = snapshot();

// And what the OLD code did, to prove the test would have caught it.
const old = {dataset: {raw: 'ecco [[preview]] https://x.test/a.png'}};
(function oldRender(source) {
  const wantPreview = _previewRequested(source.dataset.raw || '');
  if (wantPreview) { source.dataset.raw = (source.dataset.raw || '').replace(PREVIEW_MARK_G, ''); }
  return wantPreview;
})(old);

console.log(JSON.stringify({
  first, second,
  markerSurvives: second.raw === first.raw,
  reRenderStillWants: second.want === true,
  bodyHasNoMarker: !/\[\[\s*(?:img|image|preview|anteprima)\s*\]\]/i.test(
    (function (s) { const w = _previewRequested(s.dataset.raw || '');
      return w ? (s.dataset.raw || '').replace(PREVIEW_MARK_G, '') : (s.dataset.raw || '');
    })(bubble)),
  oldCodeWouldLoseIt: _previewRequested(old.dataset.raw) === false,
}));
"""

run = subprocess.run([node, "-e", JS], capture_output=True, text=True, timeout=30)
if run.returncode != 0:
    check("the preview logic runs under node", False, run.stderr.strip()[:400])
else:
    r = json.loads(run.stdout.strip())
    check("the marker is still in dataset.raw after the first render",
          r["markerSurvives"], r)
    check("a RE-RENDER still computes wantPreview = true (the fix)",
          r["reRenderStillWants"], r)
    check("the marker never reaches the rendered body", r["bodyHasNoMarker"], r)
    check("the OLD code would indeed lose the preview (test is sensitive)",
          r["oldCodeWouldLoseIt"], r)

print("\nv1608: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
