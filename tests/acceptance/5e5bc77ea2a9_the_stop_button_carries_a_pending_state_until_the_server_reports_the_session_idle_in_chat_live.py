#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the Stop button carries a PENDING state until the server) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""5e5bc77ea2a9 — the Stop button carries a PENDING state until the server
reports the session idle.

Measured 2026-12-20 (diagnosis of session `architect`): pressing Stop looked
like a no-op for ~20 seconds. The abort is COOPERATIVE — the server honours
the flag at the next step boundary and while a model call is in flight
nothing visibly happens — and the button was fire-and-forget: no state, no
feedback, so the operator pressed it again and concluded Stop was broken.

The fix keeps the button in a pending state from the press until the SERVER
itself reports the session inactive in `GET /api/chat/live` — the feedback
ends when the fact does, not when the request was sent:

  A  a per-session pending registry exists and `stopRun` sets it on press
  B  a watcher polls /api/chat/live and clears the pending state only when
     the session is no longer active (offline = keep waiting, never guess)
  C  `refreshSendBtn` renders the pending state on the composer button
  D  the watcher is bounded (it cannot poll forever)

Deterministic: source-level over the WebUI bundle, no browser, no server.
Run: python3 tests/acceptance/5e5bc77ea2a9_the_stop_button_carries_a_pending_state_until_the_server_reports_the_session_idle_in_chat_live.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


FEED = _read("webui", "assets", "app", "15-feed.js")

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: %s" % (detail,)) if detail else ""))


check("A1 a per-session stop-pending registry exists",
      "const _stopPending = {};" in FEED)
_i = FEED.index("function stopRun()")
_j = FEED.index("/* JAG-431o", _i)
STOP = FEED[_i:_j]
check("A2 stopRun marks the on-screen session pending on press",
      "_stopPending[sessionId] = true" in STOP)
check("A3 stopRun starts the settle watcher for that session",
      "_watchStopSettled(sessionId)" in STOP)

_i = FEED.index("async function _watchStopSettled")
WATCH = FEED[_i:_i + 1600]
check("B1 the watcher polls /api/chat/live",
      'api("GET", "/api/chat/live")' in WATCH)
check("B2 the watcher clears pending only when the session leaves `active`",
      "active.indexOf(sid) < 0" in WATCH and "delete _stopPending[sid]" in WATCH)
check("B3 clearing the pending state repaints the button",
      "refreshSendBtn()" in WATCH)
check("D1 the watcher is bounded (a poll count ceiling exists)",
      "i < 50" in WATCH or "i < 40" in WATCH or "i < 60" in WATCH, WATCH[:200])

_i = FEED.index("function refreshSendBtn()")
BTN = FEED[_i:_i + 3400]
check("C1 refreshSendBtn renders the pending state for the current session",
      "_stopPending[sessionId]" in BTN and '"stopping"' in BTN)
check("C2 the pending render disables the button and says why",
      "b.disabled = true" in BTN and "stop requested" in BTN)

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
