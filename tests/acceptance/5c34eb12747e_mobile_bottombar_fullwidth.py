#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (on a portrait phone the bottom nav spans the WHOLE viewport.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""5c34eb12747e — on a portrait phone the bottom nav spans the WHOLE viewport.

Operator, verbatim: *"Is there a misalignment of the ui in mobile mode low bar not fully
width when sessions button clicked tonshow sessions. Only the chat thread shall put so
since vertical bar took space other view not."*

Measured live at 390×844 (zoom 1.0) BEFORE the change: `#tabbar` was a child of the chat
column, which the 44px in-flow `#toolsBar` (un-hidden by `_updateTreeTools()`, and never
hidden on mobile unless `show-right`) had already narrowed — so the bar measured 346px
with a 44px gap on its right (`gap = 44`) instead of the 390px viewport.

The fix is deliberate and minimal: the rail STAYS in flow, so the CHAT transcript keeps
its 44px inset (the rail really occupies space, exactly the operator's intent) — only the
NAV BAR is widened to the viewport, and the rail's foot is lifted above it so its lowest
control is not hidden behind the bar.

Contract (deterministic, static — no browser, no server, no model):
  A) the block exists and is gated on the portrait phone (`max-width: 900px` +
     `min-height: 501px`, so the landscape rail below is never touched);
  B) the block widens `#tabbar` to `100vw / zoom` and clears `max-width`;
  C) the block lifts the rail's foot above the bar (`--sf-bottombar` padding);
  D) the chat transcript keeps its inset — the block does NOT move the rail out of flow
     and does NOT pad the chat column (that would be a second, wrong fix);
  E) the landscape rail block still owns its own 44px-wide `#tabbar` (the two never
     fight: different media queries, and the landscape one comes later);
  F) the desktop/portrait base layout is untouched by this block.

Run: python3 tests/acceptance/5c34eb12747e_mobile_bottombar_fullwidth.py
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
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


_GATE = "@media (max-width: 900px) and (min-height: 501px)"
_IDX = UI.find(_GATE)
_BLK = UI[_IDX:]
_BLK = _BLK[:_BLK.find("\n  }") + 4] if "\n  }" in _BLK else _BLK
# The landscape rail that turns #tabbar itself into a right rail, later in the sheet.
_RAILB = UI[UI.find("@media (orientation: landscape) and (max-height: 500px) and (max-width: 900px)"):]
_RAILB = _RAILB[:_RAILB.find("\n  }") + 4] if "\n  }" in _RAILB else _RAILB

# ---- A. the block exists, once, gated for the portrait phone --------------------
check("A0 the portrait-phone block exists and is scoped to min-height 501px",
      _IDX != -1 and UI.count(_GATE) == 1 and len(_BLK) > 80, len(_BLK))

# ---- B. the nav bar spans the viewport -----------------------------------------
check("B1 #tabbar is widened to the full viewport (100vw / zoom)",
      "#tabbar { width: calc(100vw / var(--zoom, 1)); max-width: none; }" in _BLK)

# ---- C. the rail's foot is lifted above the bar --------------------------------
check("C1 the rail's lowest control is lifted above the bottom bar",
      "#toolsBar { padding-bottom: var(--sf-bottombar, 0px); }" in _BLK)

# ---- D. the chat keeps its inset (NOT the fixed-rail fix) ----------------------
check("D1 the fix does not move the rail out of flow (chat keeps its 44px inset)",
      "position: fixed" not in _BLK and "position:fixed" not in _BLK)
check("D2 the fix does not pad the chat column (that would be a second truth)",
      '[data-col="chat"]' not in _BLK and "padding-right: 44px" not in _BLK)

# ---- E. the landscape rail is a different media query and still owns #tabbar ----
check("E1 the landscape rail block is untouched and still 44px wide",
      "width: 44px; height: auto; min-height: 0;" in _RAILB)

# ---- F. the base layout is untouched by this block -----------------------------
check("F1 the block adds no base-layout rule outside its own media query",
      "#topbar { position: sticky; top: 0; z-index: 25; }" not in _BLK
      and "#app { margin-left: 44px; }" not in _BLK)

print("\n---\nv1476: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
