#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (a skill pill is a door, and the jump arrow is a persistent state.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""1b0d30ec3a09 — a skill pill is a door, and the jump arrow is a persistent state.

Two live reports (2026-11-08):
  * "when a skill is loaded in the message box I'd like click on it, it will open it
    in the editor" — the composer pill was display-only;
  * "the arrow to go to the latest message does not appear always, only if moving
    the wheel mouse; it shall be persistent if the window/side is not to the
    bottom" — its visibility was painted only when a scroll event happened to fire.

Deterministic: reads webui/index.html, no browser, no network.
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


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def fn(sig):
    start = HTML.index(sig)
    tail = HTML[start + len(sig):]
    for stop in ("\nfunction ", "\n/* ", "\n$(", "\nlet ", "\nconst "):
        i = tail.find(stop)
        if i > 0:
            tail = tail[:i]
    return tail


# ---- A: the skill pill opens the skill in the editor ----------------------
_chips = fn("function _renderCmdChips()")
check("A1 a real skill renders as a BUTTON carrying the skill name",
      "data-skill=" in _chips and "const tag = skill ? 'button' : 'span';" in _chips)
check("A2 a UI command / unknown token stays a plain pill (nothing to open)",
      "skill ? 'button' : 'span'" in _chips)
check("A3 one delegated click opens the skill through the ONE existing door",
      "openSkillInEditor(b.getAttribute(\"data-skill\"))" in _chips
      and "async function openSkillInEditor(name)" in HTML)
check("A4 that door really opens the file editor",
      "openInEditor(d.abspath || d.path, { mode: \"code\" })" in
      fn("async function openSkillInEditor(name) {"))
check("A5 the skill chip is announced as a control, not as text",
      "'open the ' + label + ' skill in the editor'" in _chips)
check("A6 hover/focus read as interactive",
      "#cmdChips button:hover" in HTML and "#cmdChips button:focus-visible" in HTML)

# ---- B: the jump arrow follows the real scroll state ----------------------
_uj = fn("function updateJump() {")
# 2026-12-08: the same predicate, now computed from ONE batch of geometry reads
# (`sh`/`ch`/`st`) instead of re-reading scrollHeight after a style write.
check("B1 visibility is a STATE (overflow && not at the bottom)",
      "const show = (sh - ch > 80) && (sh - st - ch >= 48);" in _uj
      and "b.hidden = !show;" in _uj)
# 2026-12-08: the resize handler now SCHEDULES the measurement instead of running
# updateJump inline — a window-edge drag fires many resizes per frame and updateJump
# forces a layout. The INTENT (a resize re-measures the arrow) is unchanged.
check("B2 a resize re-measures it (coalesced to one frame)",
      'window.addEventListener("resize", () => _scheduleJump());' in HTML)
check("B3 a change of the log/chat box re-measures it (content growth, composer)",
      "new ResizeObserver(() => updateJump())" in HTML
      and '_jro.observe($("log"))' in HTML)
# 2026-12-08: buildDotRail used to run updateJump() AND _scheduleJump(), so a history
# rebuild paid TWO synchronous layouts of the fresh transcript (65 ms each, measured).
# The scheduled call alone re-measures once the frame paints; the intent is unchanged.
check("B4 every chat re-render re-measures it (one scheduled measure, no sync duplicate)",
      "_scheduleJump();   // v883: the DOM changed" in fn("function buildDotRail() {")
      and "updateJump();" not in fn("function buildDotRail() {"))
# 2026-12-08: updateJump (geometry reads) is now coalesced to one measure per frame via
# _scheduleJump on the log's own scroll too; the bottom-pin intent is unchanged.
check("B5 the scroll listener still tracks the bottom pin (updateJump coalesced per frame)",
      # 2026-12-17: the stick verdict is guarded on the HEIGHT not shrinking — a fold that
      # shrinks #log clamps scrollTop and fires `scroll`, and judging _nearBottom() on that
      # clamp flipped stick ON mid-transcript (the operator's collapse/re-open yank). The
      # re-measure stays coalesced per frame, now on its own line.
      '$("log").addEventListener("scroll"' in HTML
      and "if (log.scrollHeight >= _logSh) _setStick(_nearBottom());" in HTML
      and '_logSh = log.scrollHeight;\n  _scheduleJump();' in HTML)
# 2026-12-08: the capture listener now coalesces to one measurement per frame
# (`_scheduleJump`) and is passive — the INTENT (any scroller in the page still
# re-measures the arrow) is unchanged; it no longer forces a layout per scroll event.
check("B6 any scroller in the page re-measures it (capture, coalesced, passive)",
      'document.addEventListener("scroll", () => _scheduleJump(), { capture: true, passive: true });' in HTML)
check("B7 every DOM change re-measures it, coalesced to one frame",
      "function _scheduleJump()" in HTML
      and "new MutationObserver(_scheduleJump)" in HTML
      and "{ childList: true, subtree: true, characterData: true }" in HTML
      and "_scheduleJump();   // v883" in HTML)
# 2026-12-08 (measured, Chrome DevTools trace): writing `b.style.bottom` before reading
# the geometry invalidated layout, so the reads that followed forced a synchronous
# reflow of the whole transcript (65 ms on a 12k-node chat). The function must READ all
# geometry first and WRITE last: `_dotRailCur()` (the last reader) must precede
# `b.style.bottom` (the first writer).
check("B8 geometry is read BEFORE any write (no write-then-read forced reflow)",
      _uj.index("_dotRailCur();   // reads the message rects")
      < _uj.index("if (chat) b.style.bottom ="))
# 2026-12-08 (measured, Chrome DevTools ForcedReflow trace): a history REBUILD appends
# ~130 items in one SYNCHRONOUS loop, and every who()/toolCard() calls scroll(), which ran
# updateJump() inline — a forced synchronous layout of the still-growing transcript ONCE
# PER ITEM (214 ms inside updateJump on the 768 KB chat; whole reflow 224 ms -> 33 ms after
# the fix). During replay there is nothing to scroll to yet, so scroll() must DEFER the
# measure to the ONE coalesced frame after the build; only the live path may run it inline.
_si = HTML.index("function scroll() {")
_sc = HTML[_si:HTML.index("function _jumpLogToBottom(", _si)]
check("B9 a history rebuild defers the measure (no per-item forced reflow)",
      "if (_historyReplaySession === sessionId) { _scheduleJump(); return; }" in _sc
      and "updateJump();" in _sc)

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
