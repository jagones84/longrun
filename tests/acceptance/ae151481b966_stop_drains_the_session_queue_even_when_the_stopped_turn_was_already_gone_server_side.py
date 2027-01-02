#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (Stopping a turn drains THIS session's queue even when the turn) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""ae151481b966 — Stopping a turn drains THIS session's queue even when the turn
the page stopped was ALREADY gone server-side (a phantom handle).

WHY: operator, 2026-12-13 — *"message remain unsent even if i stop the fucking llm
why that stop shall sent the qeued message caus im stopping the CURRNE T ONLY"*.
The queue was drained from exactly ONE place: the aborted turn's terminal `done`.
When the page held a STALE `turnSSE[sid]` for a turn the server had ALREADY ended,
the queue branch in send() still queued the message (a phantom look busy), the Stop
abort found nothing to stop — measured in `architect.log`: `chat.abort
{"session":"architect","stopped":{"terminal":false,...}}` — so NO `done` ever fired
and the message sat in the strip for ever.

The fix settles the stopped session against the server: still running -> follow it
(its own `done` drains); idle -> drop the phantom handle and drain the queue now.
The watchdog's own idle branch (`reconcileTurn`) drains it too, so a phantom without
a Stop press cannot strand the strip either.

Pinned here:
  A) stopRun settles the stopped session (it no longer trusts the `done` alone);
  B) the settle re-attaches while the turn is really running, and on idle drops the
     stale handle and flushes the queue;
  C) reconcileTurn's idle branch flushes the queue too;
  D) the scoped abort is unchanged (Stop still targets the session on screen).

Run: python3 tests/acceptance/ae151481b966_stop_drains_the_session_queue_even_when_the_stopped_turn_was_already_gone_server_side.py
"""
import io as _io
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read_spa(_root):
    """index.html plus the extracted assets as one source string."""
    with _io.open(os.path.join(_root, "webui", "index.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    _refs = re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html)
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


UI = _read_spa(REPO)


def _block(start, end):
    i = UI.index(start)
    return UI[i:UI.index(end, i)]


stop = _block("function stopRun()", "/* JAG-431o")
settle = _block("async function _settleStoppedTurn", "function stopRun()")
reconcile = _block("async function reconcileTurn", "function settleLostStream")

# ---- A. stopRun settles the stopped session ----------------------------------
check("A1 stopRun calls the settle after requesting the abort",
      "_settleStoppedTurn(sessionId)" in stop)
check("A2 the settle is NOT guarded by `!turnSSE[sessionId]` (a phantom must settle too)",
      "_settleStoppedTurn(sessionId)" in stop
      and "turnSSE[sessionId]) attachIfRunning" not in stop)

# ---- B. the settle: follow a real turn, drain the queue when idle -------------
check("B1 the settle asks the server which turns are really running",
      'api("GET", "/api/chat/live")' in settle)
check("B2 still-running -> re-attach and follow (its own `done` drains the queue)",
      "attachTurn(sid, _resumeIdFor(sid))" in settle
      and "active.indexOf(sid) >= 0" in settle)
check("B3 idle -> the stale local handle is dropped (it is a phantom)",
      "delete turnSSE[sid]" in settle)
check("B4 idle -> THIS session's queue is drained now",
      "flushQueue(sid)" in settle)

# ---- C. the watchdog's idle branch drains the queue too ----------------------
check("C1 reconcileTurn, once the server says the session is idle, flushes its queue",
      "setRunning(sid, false)" in reconcile and "flushQueue(sid)" in reconcile)

# ---- D. the scoped abort is unchanged ----------------------------------------
check("D1 stopRun still posts the per-session abort",
      'api("POST", "/api/chat/abort", { session: sessionId })' in stop)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
