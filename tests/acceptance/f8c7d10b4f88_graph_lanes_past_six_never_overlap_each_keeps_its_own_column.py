#!/usr/bin/env python3
"""f8c7d10b4f88 — graph lanes past six never overlap, each keeps its own column

WHY: <the measurement that shows the defect>.

Run: python3 tests/acceptance/f8c7d10b4f88_graph_lanes_past_six_never_overlap_each_keeps_its_own_column.py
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
