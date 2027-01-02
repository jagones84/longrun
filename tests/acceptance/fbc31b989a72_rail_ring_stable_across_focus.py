#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the rail ring uses one per-session value, regardless of focus.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""fbc31b989a72 — the rail ring uses one per-session value, regardless of focus.

Reported (operator, 2026-11-24): the saturation ring changes when leaving a
session, then returns to its earlier value when that session is selected again.

Root cause: the selected row was first rendered from its `/api/sessions` row,
then `_repaintCtx()` overwrote that same row from the focused chat's separate
`/api/context` meter. Non-selected rows kept their own session snapshots. Thus
the selected row had two competing values, and focus changes switched which one
was visible.

Contract:
  A) every rail ring renders from its own session row, with no active-session
     special case or live-meter element IDs;
  B) repainting the current chat's live context must not mutate a rail row;
  C) a session switch clears the composer meter immediately, before the
     asynchronous context response for the new session arrives.

Run: python3 tests/acceptance/fbc31b989a72_rail_ring_stable_across_focus.py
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

HTML = _read_spa(REPO)

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:260]) if detail else ""))


def function_body(name):
    match = re.search(r"function\s+" + re.escape(name) + r"\s*\([^)]*\)\s*\{", HTML)
    if not match:
        return ""
    start = match.end()
    depth = 1
    for pos in range(start, len(HTML)):
        if HTML[pos] == "{":
            depth += 1
        elif HTML[pos] == "}":
            depth -= 1
            if depth == 0:
                return HTML[start:pos]
    return ""


ring = function_body("_ctxRingHtml")
repaint = function_body("_repaintCtx")
switch = function_body("selectSession")

# 2026-12-05 (operator: the left panel's number must equal the composer's): the ACTIVE
# row renders the composer's LIVE number (ctx_pct: _ctxPct override scoped to
# s.id === sessionId); every other row still renders its own snapshot. The old pin
# ("sessionId not in ring") pinned the divergence the operator reported.
check("A1 rail ring renders that row's ctx_pct; the ACTIVE row shows the composer's live number",
      "s.ctx_pct" in ring and "s.id === sessionId" in ring
      and "ctx_pct: _ctxPct" in ring and "isActive" not in ring)
check("A2 rail ring has no active-only ids that live repaint can target",
      all(token not in ring for token in (
          'id=\"ctx-meter\"', 'id=\"ctxRing\"', 'id=\"ctxPctTop\"')))
check("B1 the live meter repaint does not write into any rail ring",
      all(token not in repaint for token in (
          '$(\"ctx-meter\")', '$(\"ctxRing\")', '$(\"ctxPctTop\")',
          "strokeDashoffset")))
check("C1 session switch clears the old live context before requesting the new one",
      bool(re.search(r"setSessionId\(s\.id\);[\s\S]*?ctxNa\([^)]*\);[\s\S]*?loadCtx\(\)", switch)))

print("---")
ok = sum(results)
print("fbc31b989a72: %d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
