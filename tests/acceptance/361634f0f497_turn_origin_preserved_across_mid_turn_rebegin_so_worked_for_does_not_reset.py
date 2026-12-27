#!/usr/bin/env python3
"""361634f0f497 — turn origin preserved across a mid-turn re-begin so
"Worked for" does not reset to seconds.

WHY (measured 2026-12-27 19:05 screenshot, telegram session): TURN.4 header
read "WORKED FOR 20.0S · 5 STEPS" above a 19:01 user message while the turn
was STILL running (real elapsed ~240s). The client clock paints
`Date.now()-_turnT0` (04-toolcards.js _turnPaint), and _turnT0 is rebased to
the server-published origin (`_setTurnOrigin`/`_turnRebase`). Two resets:

  * server: events.turn_begin stamps `_origin = now` whenever started_ts is
    not passed, OVERWRITING _ACTIVE_CHAT[sid].started_ts even when that
    session's turn is already active (api_v02 chat/runner and the sync chat
    path call turn_begin bare) — and publishes chat.run with the NEW origin.
    register_active (streaming path) overwrites the same way.
  * client: _setTurnOrigin stores whatever arrives last; _turnRebase then
    sets `_turnT0 = o*1000` unconditionally — a later origin moves the clock
    start FORWARD, so a 240s turn repaints as ~20s.

Fix pinned here:
  A  backend: a second turn_begin for an already-active session (no explicit
     started_ts) PRESERVES the first origin; chat.run carries the original.
  B  backend: register_active preserves the earliest started_ts while active.
  C  backend: a fresh turn after turn_end gets a fresh origin (no leak).
  D  client (source): _setTurnOrigin keeps the EARLIEST origin per session
     while a turn is open — a later origin can never move _turnT0 forward.
  E  client (source): _turnRebase only moves _turnT0 earlier/equal.

Run: python3 tests/acceptance/361634f0f497_*.py
"""
import os
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.core import events as EV  # noqa: E402

SID = "timer-pin-session"
EV.turn_end(SID, None, publish_done=False)

# ---- A) mid-turn re-begin preserves the origin -------------------------------
t0 = time.time() - 240.0
tok1 = EV.turn_begin(SID, started_ts=t0)
info1 = EV.active_info(SID)
time.sleep(0.02)
tok2 = EV.turn_begin(SID)  # bare re-begin, as api_v02/sync callers do
info2 = EV.active_info(SID)
check("A1 second bare turn_begin preserves the first origin",
      info1 and info2 and abs(info2.get("started_ts", 0) - t0) < 0.01,
      (info1, info2))
EV.turn_end(SID, tok2, publish_done=False)
EV.turn_end(SID, tok1, publish_done=False)

# ---- B) register_active preserves earliest origin while active ---------------
EV.register_active(SID, {"started_ts": t0, "tok": tok1})
EV.register_active(SID, {"started_ts": time.time(), "tok": tok2})
info3 = EV.active_info(SID)
check("B1 register_active keeps the earliest started_ts while active",
      info3 and abs(info3.get("started_ts", 0) - t0) < 0.01, info3)
EV.turn_end(SID, None, publish_done=False)

# ---- C) fresh turn after end gets a fresh origin ------------------------------
tok3 = EV.turn_begin(SID)
info4 = EV.active_info(SID)
check("C1 a fresh turn after turn_end stamps a new origin",
      info4 and info4.get("started_ts", 0) > t0 + 60, info4)
EV.turn_end(SID, tok3, publish_done=False)

# ---- D/E) client guards (source) ----------------------------------------------
JS = open(os.path.join(REPO, "webui/assets/app/04-toolcards.js"),
          encoding="utf-8").read()
seg = JS[JS.index("function _setTurnOrigin"):JS.index("let _turnAnchor")]
check("D1 _setTurnOrigin keeps the earliest origin (Math.min / guard)",
      "Math.min" in seg or ("_turnOrigins[sid]" in seg and "<" in seg
                            and "existing" in seg), seg[:400])
check("E1 _turnRebase never moves _turnT0 forward (earlier-or-equal guard)",
      "Math.min" in seg or "_o * 1000 < _turnT0" in seg or "<= _turnT0" in seg
      or "o * 1000 <= _turnT0" in seg, seg[:400])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
