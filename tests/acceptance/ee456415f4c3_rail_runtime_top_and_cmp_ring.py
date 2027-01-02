#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (runtime group at the top of the rail, and the composer's saturation ring.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""ee456415f4c3 — runtime group at the top of the rail, and the composer's saturation ring.

Operator, 2026-11-21:
  *"the feed and terminal icon in the sidebar shall be placed on the very top of the
  sidebar"*
  *"the context saturation circle shall appear also in the message chat box beside left
  of the LLM name model. tiny, a circle measuring the saturation, no number percentage
  only the circle with color amber green red. dont duplicate code"*

Deterministic: reads webui/index.html, no browser.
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
RAIL = UI[UI.find('<aside id="toolsBar"'):UI.find("</aside>", UI.find('<aside id="toolsBar"'))]

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail and not ok else ""))


# ---- A: the runtime group is the rail's FIRST section ----------------------
check("A1 terminal+feed is the very first group inside tb-mid",
      RAIL.index('id="inspJumpRuntime"') < RAIL.index('id="dockBtn"')
      and RAIL.index('id="inspJumpRuntime"') < RAIL.index('id="kbSessionBtn"')
      and RAIL.index('id="inspJumpRuntime"') < RAIL.index('id="inspJump"'),
      RAIL.index('id="inspJumpRuntime"'))
check("A2 it is still the runtime group, built from the real sections",
      'const INSP_JUMP_RUNTIME = ["terminal", "feed"];' in UI
      and "(INSP_JUMP_RUNTIME.indexOf(key) >= 0 ? runt : main).appendChild(b);" in UI)
check("A3 an empty group still collapses to nothing (no blank space at the top)",
      "#toolsBar #inspJumpRuntime:empty { display: none; }" in UI)

# ---- B: the composer's numberless saturation ring --------------------------
check("B1 a ring element sits LEFT of the model button in the composer bar",
      'id="cmpCtx"' in UI
      and RAIL.find('id="cmpCtx"') == -1   # it is the composer, not the rail
      and UI.index('id="cmpCtx"') < UI.index('id="model-btn"'))
check("B2 it is tiny and NUMBERLESS (a circle, no percentage)",
      ".cmp-ctx .mring { width: 13px; height: 13px; }" in UI
      and "_setCmpRing" in UI
      and '"cmp-ctx " + lvl' in UI
      and "cmpCtxRing" in UI)
check("B3 three colour bands: green / amber / red",
      ".cmp-ctx.lvl-ok .mfill { stroke: var(--ok); }" in UI
      and ".cmp-ctx.lvl-warn .mfill { stroke: var(--warn); }" in UI
      and ".cmp-ctx.lvl-hot .mfill { stroke: var(--err); }" in UI
      # 2026-12-08: the thresholds moved into ONE `_ctxLvl`, shared with the rail ring, so
      # the two rings of one chat cannot sit in different bands. Same 50/70 bands.
      and 'pct >= 70 ? "hot" : (pct >= 50 ? "warn" : "ok")' in UI
      and 'const lvl = "lvl-" + _ctxLvl(p);' in UI)
check("B4 it reads the SAME number as the rail meter (no second source)",
      # M3 turned the cross-module writers into setters: the painter is fed
      # `_ctxPct` (the rail's number) and cleared with null; there is no second
      # source. The `(pct)` form is the setter DEFINITION, not a call site.
      "_setCmpRing(_ctxPct);" in UI and "_setCmpRing(null);" in UI
      and "function _setCmpRing(" in UI)
check("B5 the ring geometry is ONE shared helper (rail + composer)",
      "function _ringCircles(" in UI
      and UI.count("function _ringCircles(") == 1
      and "+ _ringCircles(\"\", pct) +" in UI         # the rail snapshot uses it
      and "+ _ringCircles(' id=\"cmpCtxRing\"', p) +" in UI)  # the composer ring uses it

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
