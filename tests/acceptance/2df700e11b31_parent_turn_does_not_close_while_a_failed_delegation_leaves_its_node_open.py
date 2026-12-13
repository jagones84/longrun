#!/usr/bin/env python3
"""2df700e11b31 — parent turn does not close while a failed delegation leaves its node open

WHY: <the measurement that shows the defect>.

Run: python3 tests/acceptance/2df700e11b31_parent_turn_does_not_close_while_a_failed_delegation_leaves_its_node_open.py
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
