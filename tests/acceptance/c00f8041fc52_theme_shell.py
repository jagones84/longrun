#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (themed popups, graphic topbar indicators, and a zoom-proof shell (JAG-359).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""c00f8041fc52 — themed popups, graphic topbar indicators, and a zoom-proof shell (JAG-359).

Static guards only (deterministic, no model, no network):

  A) the theme reaches the settings window and every popup — they were pinned to
     the indigo dark surface (#0f1320 / #1e293b) and ignored the active theme;
  B) the topbar ctx/sandbox indicators are compact GRAPHICS (a ring + %, a status
     dot), not debug text, and the ctx one turns RED from 70% up;
  C) the shell fills the real viewport at any zoom (the CSS `zoom` on <html> used
     to scale the body's `100dvh` and leave a gap at the bottom).

Run: python3 tests/acceptance/c00f8041fc52_theme_shell.py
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


def check(name, cond, extra=""):
    ok = bool(cond)
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(extra)) if extra else ""))


# --- A: the theme reaches the settings window + every popup ------------------
check("A1 no popup is pinned to the indigo dark surface any more",
      "background: #0f1320;" not in HTML, "")
check("A2 the settings window paints with the theme token",
      "#settingsWin { position: fixed" in HTML and "background: var(--menubg);" in HTML, "")
check("A3 the harness/tools cards use tokens, not raw slate hexes",
      "#1e293b" not in HTML and "#0b1020" not in HTML, "")

# --- B: the topbar indicators are graphics -----------------------------------
check("B1 the composer context control is a ring; the inspector shows its percentage",
      'class="cmp-ctx" id="cmpCtx"' in HTML and 'class="mring"' in HTML
      and '<span id="ctxPct" class="ctxpct">' in HTML, "")
check("B2 the composer ring uses model-aware 50% and 70% colour bands",
      # 2026-12-08: the thresholds moved into ONE `_ctxLvl` shared by the rail ring and the
      # composer ring (the rail stayed accent below 70%). The 50/70 bands are unchanged.
      'pct >= 70 ? "hot" : (pct >= 50 ? "warn" : "ok")' in HTML
      and 'const lvl = "lvl-" + _ctxLvl(p);' in HTML
      and "function _setCmpRing(pct)" in HTML
      and "function _ringCircles(attr, pct)" in HTML, "")
check("B3 the ctx CSS turns the ring AND the % red when hot",
      ".pill.meter.hot .mfill { stroke: var(--err); }" in HTML
      and ".pill.meter.hot b { color: var(--err); }" in HTML, "")
check("B4 each rail tooltip carries that session's used/budget detail",
      '"context: " + pct + "% of the budget ("' in HTML
      and "s.ctx_tokens" in HTML and "s.ctx_budget" in HTML, "")
check("B5 the sandbox pill is a status dot + one short word",
      'class="pill sbox" id="sbxPill"' in HTML and 'class="sdot" id="sbxDot"' in HTML
      and 'id="sbxTxt"' in HTML, "")
check("B6 the sandbox dot is green when isolated, amber otherwise",
      "#sbxPill.ok .sdot { background: var(--ok);" in HTML
      and "#sbxPill.warn .sdot { background: var(--warn);" in HTML, "")
check("B7 the backend detail moved to the sandbox tooltip",
      '"sandbox backend: " + sb.backend + " (requested: "' in HTML
      and 'sb.isolated ? " — sandboxed (isolated)" : " — host execution, no sandbox"' in HTML, "")

# --- C: the shell fills the viewport at any zoom -----------------------------
check("C1 the body height is divided by the live zoom",
      "height: calc(100dvh / var(--zoom, 1));" in HTML, "")
check("C2 applyZoom publishes the live zoom as --zoom",
      'document.documentElement.style.setProperty("--zoom", String(_zoom));' in HTML, "")
check("C3 a default --zoom exists (so the shell is right before applyZoom runs)",
      "--zoom: 1;" in HTML, "")

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
