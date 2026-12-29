#!/usr/bin/env python3
"""ee9e5ff6df79 — remains loop decides continuation from the closing REMAINS block under the round cap

WHY: the OPTIONAL REMAINS loop (operator, 2026-12-29) turns the agent's own
closing **REMAINS** block into one more detached turn, bounded by a per-session
round cap. The decision is made from TEXT alone and must never loop: an empty
block ("nothing"), the loop OFF, or the cap reached all mean "do not continue".
This pins that contract so a later edit cannot turn a quiet turn into an
unbounded one.

Run: python3 tests/acceptance/ee9e5ff6df79_remains_loop_decides_continuation_from_the_closing_remains_block_under_the_round_cap.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.plan import remains_loop  # noqa: E402
from longrun.util import paths  # noqa: E402

SID = "ee9e5ff6df79-remains-loop"
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


ON = {"enabled": True, "max_rounds": 3}
OFF = {"enabled": False, "max_rounds": 3}

# ---- parse_remains: the answer's own block, nothing else -------------------
LIST = ("**DONE**\n- shipped X\n\n**VERIFIED**\nran Y\n\n"
        "**REMAINS** (open items or `nothing`)\n- wire the UI\n- add a pin\n")
check("P1 a real REMAINS block yields its open items",
      remains_loop.parse_remains(LIST) == ["wire the UI", "add a pin"],
      remains_loop.parse_remains(LIST))
check("P2 the word nothing means NO open items",
      remains_loop.parse_remains("**REMAINS** (open items or `nothing`)\nnothing") == [])
check("P3 an empty block means NO open items",
      remains_loop.parse_remains("**REMAINS**\n") == [])
check("P4 no REMAINS heading at all means NO open items",
      remains_loop.parse_remains("**DONE**\n- all good") == [])
check("P5 a following ALL-CAPS heading closes the block",
      remains_loop.parse_remains(
          "**REMAINS**\n- one item\n**NOTES**\n- dropped") == ["one item"])
check("P6 the value may ride inline on the heading line",
      remains_loop.parse_remains("**REMAINS** a single open item") == ["a single open item"])
check("P7 numbered / bulleted prefixes are stripped",
      remains_loop.parse_remains("REMAINS\n1. first\n2) second\n\u2022 third")
      == ["first", "second", "third"])
check("P8 a blank/None answer is empty", remains_loop.parse_remains("") == []
      and remains_loop.parse_remains(None) == [])

# ---- decide: the loop is OFF by default, bounded, and never resets silently
check("D1 disabled + open items => do NOT continue (reason disabled)",
      remains_loop.decide(SID, LIST, cfg=OFF) == {"continue": False,
                                                  "reason": "disabled",
                                                  "items": ["wire the UI",
                                                            "add a pin"]})
dec = remains_loop.decide(SID, LIST, cfg=ON)
check("D2 enabled + open items => CONTINUE with a bounded message",
      dec.get("continue") is True and dec.get("reason") == "remains_open"
      and dec.get("rounds") == 1 and dec.get("max_rounds") == 3
      and "wire the UI" in (dec.get("message") or "")
      and "add a pin" in (dec.get("message") or ""), dec)
check("D3 an EMPTY block never continues (reason remains_empty)",
      remains_loop.decide(SID, "**REMAINS**\nnothing", cfg=ON)
      == {"continue": False, "reason": "remains_empty", "items": []})

# ---- the per-session round counter is the ONLY state, reset on empty -------
remains_loop.reset(SID)
check("C1 a fresh session has spent no extra round", remains_loop.rounds(SID) == 0)
remains_loop.bump(SID)
remains_loop.bump(SID)
check("C2 bump advances the counter", remains_loop.rounds(SID) == 2)
capped = remains_loop.decide(SID, LIST, cfg={"enabled": True, "max_rounds": 2})
check("C3 at the cap the loop STOPS (reason remains_max_rounds)",
      capped.get("continue") is False and capped.get("reason") == "remains_max_rounds"
      and capped.get("rounds") == 2, capped)
remains_loop.reset(SID)
check("C4 reset clears the chain", remains_loop.rounds(SID) == 0)

# ---- the store lives under the isolated REMAINS_DIR, never another home ----
check("S1 the counter file lives in paths.REMAINS_DIR",
      os.path.dirname(remains_loop._store(SID)) == paths.REMAINS_DIR)

# ---- config: the effective section defaults to the loop OFF ----------------
check("G1 the shipped default keeps the loop OFF",
      remains_loop.config().get("enabled") is False)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
