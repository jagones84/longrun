#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (history replay never kills live worked-for timer) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""b73f9bb170c1 — history replay never kills live worked-for timer

WHY: operator 2026-12-15: the live "Worked for" clock reset mid-turn instead of
showing the whole-turn total. A history/replay fill calls _turnEnd(duration, false)
while a turn is open; it must not wipe the live _turnT0.

Run: python3 tests/acceptance/b73f9bb170c1_history_replay_never_kills_live_worked_for_timer.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


src = open(os.path.join(REPO, "webui", "assets", "app", "04-toolcards.js"),
           encoding="utf-8").read()
check("C1 _turnEnd found", "function _turnEnd(seconds, fromClock)" in src)
check("C2 replay path guarded while live",
      "fromClock === false && _turnT0" in src,
      "history _turnEnd(duration,false) must not wipe a live _turnT0")
check("C3 live end still clears",
      "_turnT0 = 0" in src,
      "a finished live turn must still detach")
check("C4 timer still ticks from _turnT0",
      "Date.now() - _turnT0" in src,
      "live clock stays wall-clock total for the whole turn")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
