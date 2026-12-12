#!/usr/bin/env python3
"""e32ebb071ceb — subagent_session_stop_threading

WHY: <the measurement that shows the defect>.

Run: python3 tests/acceptance/e32ebb071ceb_subagent_session_stop_threading.py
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
