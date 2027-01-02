#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (per-turn header, activity tally, Sources block, retry.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""a6a5f3eee15a — per-turn header, activity tally, Sources block, retry.

Static source pins: the turn header must be created at the first work item of a
turn, frozen on the persisted duration, and the Sources block must sit between
the answer and the turn footer. No browser, server or network.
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

html = _read_spa(REPO)

results = []


def check(name, ok):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name)


# 2026-12-14 SUPERSEDE (operator: one header per turn): the separate turnhead fold is
# gone — the Turn.N group summary carries the timer slots itself. The property pinned
# here is unchanged: the clock starts at a real request only.
# 2026-12-16: `_turnStart` now refuses to re-zero an ALREADY OPEN turn (a mid-turn
# steer/echo bubble must not reset the clock), so the ping is gated on it having
# really started one. The property is unchanged: the clock starts at a real request.
check("A1 clock starts at a real request",
      "if (rawText != null && _turnStart(d)) _turnGroupAppendWithTurn();" in html)
check("A2 timer binds at the first work item",
      "function _turnHeadPing() {" in html
      and "_turnHeadEl = _turnGroup" in html)
check("A3 group summary carries the timer slots", '<span class="twork"></span><span class="tally"></span>' in html
      and 'class="turnhead"' not in html)
check("A4 live clock", "setInterval(_turnPaint, 1000)" in html)
check("A5 tally classes", "const _TALLY_LABEL = {" in html and "function _toolBump" not in html
      and "function _turnBump(tool)" in html)
check("A6 todo bookkeeping excluded",
      # ee8c545 (2026-11-15): `model.attempt` is a record of the model call, not work
      # either — the same guard now excludes both, with its own comment.
      'if (t.startsWith("todo.") || t === "model.attempt") return;   // plan bookkeeping / a record, not work' in html)
check("A7 frozen on chat.done", "if (d.session && d.session === sessionId) _turnEnd(d.duration_s);" in html)
check("A8 frozen on reload with persisted duration", "_turnEnd(m.duration_s, false);" in html)
check("A9 live answer attaches sources then footer",
      "const _foot = el => { _attachSources(el, t); _turnFoot(el, d); _turnEnd(d.duration_s); };" in html)
check("A10 reload attaches sources", "_attachSources(d, m.content);" in html)
check("A11 sources order after bubble / before footer",
      "if (foot) msgEl.insertBefore(el, foot); else msgEl.appendChild(el);" in html)
check("A12 sources markup", 'det.className = "sources";' in html and '"<summary>Sources · "' in html)
check("A13 fetched pages weigh more than hits", "host: pg.host || _hostOf(pg.url), weight: 2" in html)
check("A14 no borrowing a previous turn's hits", "if (!_turnT0 && !_turnHeadEl) return;" in html)
check("A15 retry button", 'rb.className = "retry"' in html and "function _retryTurn(raw, display)" in html)
check("A16 retry re-sends the model-facing raw", "send(txt, String(display == null ? txt : display));" in html)
check("A17 retry guarded while running", 'toast("this turn is still running — stop it before retrying", "warn");' in html)
check("A18 turn state resets with the chat tree",
      "_setTurnCounts({}); _setTurnCards([]); _setCiteIndex({});" in html)

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
