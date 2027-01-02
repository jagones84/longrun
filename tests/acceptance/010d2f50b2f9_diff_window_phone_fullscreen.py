#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the diff window IS the screen on a phone (the change rail stays inside).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""010d2f50b2f9 — the diff window IS the screen on a phone (the change rail stays inside).

Operator: *"La barra laterale dei diff con i bookmark dei changes è completamente
sballata. Sicuramente in formato mobile."*

The rail (`#diffMap`, the overview-ruler twin) is an `absolute` child on the RIGHT
edge of the diff window, and the window is drag-resizable with a SAVED place
(`sf_win_diff`). On a phone that place came from a wider screen, so the window
opened past the viewport's right edge and dragged the rail off the border — the
operator saw a diff with no change map. Two halves of the fix:

  * the diff joins its twins (`#pvWin` @640px, `#gitView` @720px, `#settingsWin`):
    on a phone it is the SCREEN, not a 96vw window — `top/left:0`, `transform:none`,
    `width:100%`, full height (divided by the live zoom like every other window);
  * `_openDiffView` RE-CLAMPS the saved place every time it opens, now that the box
    is measurable (`_winRestore` at boot ran on a still-`hidden` diff, `offsetWidth`
    0 → its 120px fallback), so a place from a wider screen can never push the rail
    off-screen again. The runs panel and the settings window already do this.

The window stays draggable on a desktop (0475bf046b99 C6/C7 pin the binding table) — this
only ADDS a phone layout and an open-time clamp; it removes neither.

Deterministic, offline: static pins on `webui/index.html`. Live geometry is measured
separately (headless CDP, device-metrics override — see the handoff).
Run: python3 tests/acceptance/010d2f50b2f9_diff_window_phone_fullscreen.py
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

UI = _read_spa(REPO)

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:200]) if detail and not ok else ""))


def body_of(fn, span=900):
    i = UI.find("function " + fn)
    return UI[i:i + span] if i >= 0 else ""


# --- 1. the phone layout: the diff is the screen, like its twins --------------
# The diff's OWN phone rule, anchored on the media query that opens with `#diffView {`.
_i = UI.find("#diffView[hidden] { display: none; }")
_mq = UI.find("@media (max-width: 640px) {\n    #diffView {", _i if _i >= 0 else 0)
_block = UI[_mq:_mq + 420] if _mq >= 0 else ""
check("P1 the phone rule is the diff window's own, right after its base rule",
      _i >= 0 and _mq > _i and 0 < _mq - _i < 900, "i=%d mq=%d" % (_i, _mq))
check("P2 on a phone the diff fills the screen (top/left pinned, no transform)",
      "top: 0 !important" in _block and "left: 0 !important" in _block
      and "transform: none !important" in _block and "width: 100% !important" in _block
      and "border-radius: 0 !important" in _block)
check("P3 its height is the REAL viewport (divided by the live zoom)",
      "height: calc(100dvh / var(--zoom, 1)) !important" in _block
      and "max-height: calc(100dvh / var(--zoom, 1)) !important" in _block)
check("P4 the phone rule WINS over the inline place (_winRestore/dragify write one)",
      "!important" in _block)

# --- 2. the twins share ONE anatomy (a second full-screen rule must not drift) -
check("P5 the preview window is already the screen on a phone",
      "#pvWin { top: 0; left: 0; transform: none; width: 100%;" in UI)
check("P6 the git window is already the screen on a phone",
      "#gitView { top: 0; left: 0; transform: none; width: 100vw; height: 100vh;" in UI)

# --- 3. _openDiffView re-clamps the saved place, on a measurable box -----------
# 2026-12-08: the multi-file diff (`o.sections`) block grew the function, pushing the
# re-clamp to ~1,736 chars and `_buildDiffMap()` to ~1,940 — past the old 1700 window.
# The behaviour is unchanged; widen the window so the pin sees the real body.
open_body = body_of("_openDiffView", 2200)
check("P7 _openDiffView re-clamps the saved place now that the box is visible",
      '_winRestore($("diffView"), "sf_win_diff");' in open_body)
check("P8 the re-clamp runs on the SAME storage key as the drag binding (one name)",
      '_winRestore($("diffView"), "sf_win_diff");' in open_body
      and '["#diffView", ":scope > div:first-child", "sf_win_diff"]' in UI)
# The clamp MUST land before the rail is built, or the rail would be measured against
# the still-off-screen box (the defect: bands/hit-test off the viewport edge).
check("P9 the clamp is BEFORE `_buildDiffMap()` (the rail is measured on the placed box)",
      0 <= open_body.find('_winRestore($("diffView"), "sf_win_diff");')
      < open_body.find("_buildDiffMap();"),
      "restore=%d build=%d" % (open_body.find('_winRestore($("diffView")'),
                               open_body.find("_buildDiffMap();")))
check("P10 the clamp happens AFTER unhiding (a hidden box measures 0 wide)",
      0 <= open_body.find('$("diffView").hidden = false;')
      < open_body.find('_winRestore($("diffView"), "sf_win_diff");'))
check("P11 an error diff still resets the rail (no map to draw)",
      # 2026-12-08: the guard widened to also hide the rail for a MULTI-file diff
      # (`secs`); the ERROR path still hides the map and returns — intent intact.
      'if (o.error || (secs && secs.length)) { $("diffMap").hidden = true; return; }' in open_body)

# --- 4. no regression: the window stays draggable on a desktop -----------------
check("P12 the diff window is still in the drag binding table",
      '["#diffView", ":scope > div:first-child", "sf_win_diff"]' in UI)
check("P13 _winRestore still clamps against the REAL box width (`innerWidth / z - w`)",
      "function _winRestore(box, key)" in UI and "innerWidth / z - w" in UI)

failed = [i for i, ok in enumerate(results) if not ok]
print("\n%d/%d checks passed" % (len(results) - len(failed), len(results)))
sys.exit(1 if failed else 0)
