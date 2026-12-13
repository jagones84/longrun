#!/usr/bin/env python3
"""44e30dd8b319 — subagents settings box round-trips max steps to the overlay

WHY: <the measurement that shows the defect>.

Run: python3 tests/acceptance/44e30dd8b319_subagents_settings_box_round_trips_max_steps_to_the_overlay.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
