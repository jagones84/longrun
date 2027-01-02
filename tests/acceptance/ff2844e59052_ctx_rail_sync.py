#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (ONE context number for the selected chat (rail row == composer ring).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""ff2844e59052 — ONE context number for the selected chat (rail row == composer ring).

Operator, 2026-12-05: *"nell'estpanel il context è diverso da quello che vedo nella
barra circolare del context saturation della message box ... il back-end deve essere lo
stesso delle funzioni uguali"* — the LEFT rail's active row and the composer's ring
showed two different numbers for the SAME chat.

Root cause (read from the code, not guessed): the rail paints `_ctxRingHtml(s)` from
the `/api/sessions` snapshot (persisted at turn end, backfilled only when the transcript
file changes, budget resolved against the SESSION's model), while the composer follows
`/api/context` live with the UI's CURRENT model. Two sources, one chat.

Pinned here (deterministic, structural):
  A) `_ctxRingHtml` overrides the row's snapshot with the composer's live `_ctxPct`
     when the row IS the active session — one number, everywhere;
  B) `_repaintCtx` repaints the ACTIVE row's ring in place on every live poll (the
     row would otherwise keep its snapshot until the next full rail render);
  C) every OTHER row keeps its own snapshot (the JAG-431 rule is not regressed);
  D) the repaint carries the live tokens/budget in the tooltip (never `? / ?`).

Run: python3 tests/acceptance/ff2844e59052_ctx_rail_sync.py
"""
import os
import re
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


results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


UI = _read_spa(REPO)


_i = UI.index("function _ctxRingHtml(s)")
_ring = UI[_i:UI.index("/* The composer's numberless ring", _i)]
_rp = UI.index("function _repaintCtx()")
_r = UI[_rp:UI.index("/* 2026-11-20 (operator)", _rp)]

# ---- A. the active row shows the composer's live number ----------------------
_a1 = (_ring[_ring.index("2026-12-05"):_ring.index("2026-12-05") + 220].replace("\n", " ")
       if "2026-12-05" in _ring else "override missing")
check("A1 _ctxRingHtml overrides the snapshot for the ACTIVE session",
      "s.id === sessionId" in _ring and "ctx_pct: _ctxPct" in _ring, _a1)
check("A2 the override is finite-guarded (never a fake 0%)",
      "isFinite(Number(_ctxPct))" in _ring)

# ---- B. the live poll repaints the active row in place ----------------------
check("B1 _repaintCtx repaints the ACTIVE row's ring, not only the composer's",
      "_setCmpRing(_ctxPct)" in _r
      and ".sess[data-sid=" in _r and "_ctxRingHtml({" in _r)
check("B2 the repaint is scoped to the focused chat (never a hovered row's)",
      "sessionId || \"\"" in _r)

# ---- C. the other rows keep their snapshot (JAG-431 not regressed) ----------
check("C1 the snapshot path is still the default (the override is an exception)",
      _ring.index("s.id === sessionId") < _ring.index("const _n = Number(s.ctx_pct)"))
check("C2 a row with no measurement renders a HIDDEN placeholder, never a fake ring",
      # 2026-12-13: the 2026-12-10 change (operator: "the rings still do not line up")
      # replaced `return "";` with a hidden `sess-ctx empty` slot that HOLDS the ring
      # column, so rows above/below keep one column. The JAG-431 rule is intact —
      # no measurement means nothing VISIBLE (aria-hidden), never a fabricated 0%.
      "if (pct == null) {" in _ring and 'class="sess-ctx empty"' in _ring
      and 'aria-hidden="true"' in _ring)

# ---- D. the tooltip carries the live numbers --------------------------------
check("D1 the repaint feeds the live tokens/budget into the tooltip",
      "ctx_tokens: _d.tokens" in _r and "ctx_budget: _d.budget" in _r)

failed = [i for i, ok in enumerate(results) if not ok]
print("\nv1535: %d/%d PASS" % (len(results) - len(failed), len(results)))
sys.exit(1 if failed else 0)
