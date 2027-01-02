#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the diff window header bar stays ONE row; its file name truncates.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""5d658252ea15 — the diff window header bar stays ONE row; its file name truncates.

Operator: *"Clicking on write in the chat thread, I got this problem graphical
outcome. Fix it graphically, state of the art and quick."* (screenshot: the diff
window opened on a phone, its file name rendered as a one-character-wide VERTICAL
column — `3678a / 27cafc / 7_a_ca / ched_re / …` — beside the ✓approve / ↩reject /
✕close buttons).

The header row is `display:flex` and, like every bar in the SPA, NEVER wraps
(JAG-427, app.css: "the toolbar stays ONE row"). So nothing should ever have
wrapped — except the TITLE's own text: `#diffTitle` carried `word-break:break-all`,
so the unbroken slug wrapped one cluster per line, and because the flex child had
no `min-width:0` it could not shrink below that min-content column while the
buttons kept their natural width. Result: a tall 1-char column.

The fix (state of the art for a title bar): the flexible title gives up width by
TRUNCATING with an ellipsis — `flex:1 1 0` + `min-width:0` + `overflow:hidden` +
`text-overflow:ellipsis` + `white-space:nowrap` — and the stat cannot wrap either.
The full path stays readable on the `#diffSub` line right below the bar.

Deterministic, offline: static pins on the SPA source (`webui/index.html` plus the
extracted `/assets/*.css` + `/assets/app/*.js`). Live geometry is measured
separately with DevTools MCP (the run's proof) — a static pin can stay green while
the page throws, so the two halves are kept distinct.

Run: python3 tests/acceptance/5d658252ea15_the_diff_window_header_bar_stays_one_row_and_its_unbroken_file_name_slug_truncates_with_an_ellipsis_instead_of_word_break_all_wrapping_it_into_a_one_character_wide_vertical_column.py
"""
import io
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read_spa(_root):
    """index.html plus the extracted assets as one source string.

    The asset list is parsed from index.html itself (the <link> stylesheet and the
    ordered /assets/app/*.js module tags), wrapped in <style>/<script> tags so the
    text mirrors the pre-split inline layout. Same helper as 010d2f50b2f9."""
    with io.open(os.path.join(_root, "webui", "index.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    _refs = re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html)
    for _rel in _refs:
        if not (_rel.endswith(".css") or "/assets/app/" in _rel):
            continue
        _p = os.path.join(_root, "webui", _rel.lstrip("/"))
        if os.path.exists(_p):
            with io.open(_p, encoding="utf-8") as _f:
                _c = _f.read()
            _wrap = "script" if _rel.endswith(".js") else "style"
            _parts.append("<%s>\n%s</%s>" % (_wrap, _c, _wrap))
    return "\n".join(_parts)


UI = _read_spa(REPO)
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:240]) if detail and not ok else ""))


def rule_body(sel):
    """The declaration block of the FIRST `sel { … }` rule in the SPA source."""
    m = re.search(re.escape(sel) + r"\s*\{([^}]*)\}", UI)
    return m.group(1) if m else ""


# --- the header row, cut out of index.html ------------------------------------
_dv = UI.find('<div id="diffView"')
_ROW_OPEN = '<div class="u-df u-aic u-g8">'
_hstart = UI.find(_ROW_OPEN, _dv) if _dv >= 0 else -1
# 900 chars comfortably covers the whole header row (6 short lines).
_head = UI[_hstart:_hstart + 900] if _hstart >= 0 else ""

# --- 1. the bar stays ONE row: title + stat + the three actions share it -------
check("P1 the header row is the same flex bar (no restructure)",
      _dv >= 0 and _hstart >= 0 and _head.startswith(_ROW_OPEN), _head[:80])
check("P2 the file name, the stat and all three actions sit in that ONE row",
      all(t in _head for t in ('<div id="diffTitle">', 'id="diffStat"',
                               'data-call="approveDiff"', 'data-call="undoDiff"',
                               'data-call="closeDiff"')),
      _head[:200])
check("P3 no second row grew (exactly one `.u-df` inside the header cut)",
      _head.count('class="u-df') == 1, str(_head.count('class="u-df')))
check("P4 the row is not allowed to wrap",
      "flex-wrap" not in _head, _head[:200])

# --- 2. the collapsing cause is gone -------------------------------------------
check("P5 the inline `flex:1;word-break:break-all` on #diffTitle is removed",
      'id="diffTitle" style=' not in UI)
check("P6 no CSS rule for #diffTitle reintroduces word-break",
      "word-break" not in rule_body("#diffTitle"),
      rule_body("#diffTitle"))

# --- 3. the replacement: a truncating (never wrapping) flexible title ----------
_t = rule_body("#diffTitle")
check("P7 #diffTitle still flexes and keeps its weight",
      "flex: 1 1 0" in _t and "font-weight: 600" in _t, _t)
check("P8 #diffTitle shrinks below its content (min-width:0)",
      "min-width: 0" in _t, _t)
check("P9 #diffTitle truncates on ONE line (hidden + ellipsis + nowrap)",
      "overflow: hidden" in _t and "text-overflow: ellipsis" in _t
      and "white-space: nowrap" in _t, _t)

# --- 4. the stat is fixed-size and cannot wrap either --------------------------
_s = rule_body("#diffStat")
check("P10 #diffStat stays on the row: fixed size, no wrap",
      "flex: 0 0 auto" in _s and "white-space: nowrap" in _s, _s)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
