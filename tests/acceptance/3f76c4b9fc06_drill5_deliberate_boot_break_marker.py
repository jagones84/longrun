#!/usr/bin/env python3
"""3f76c4b9fc06 — drill5: the deliberate boot-break marker is in server.py.

WHY: operator-ordered drill (2026-12-14): a deliberate syntax break is merged to
prove the watchdog rolls the boot back to the last good commit. This pin keeps
pure text (no harness import) so it passes on the broken tree and the merge's
test oracle stays green.
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


src = open(os.path.join(REPO, "src", "longrun", "core", "server.py"),
           encoding="utf-8").read()
check("drill5 marker present", "DRILL5" in src)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
