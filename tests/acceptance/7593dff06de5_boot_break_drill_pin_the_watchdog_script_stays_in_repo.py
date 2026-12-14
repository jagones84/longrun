#!/usr/bin/env python3
"""7593dff06de5 — drill pin: the in-repo watchdog script stays shipped.

Deliberately self-contained (no `longrun` import): during the boot-break drill
the merged tree cannot import the harness at all, so the merge test oracle only
stays green if the pin touches the filesystem alone.
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
WD = os.path.join(REPO, "src", "longrun", "watchdog.py")

ok = os.path.isfile(WD) and "def main(" in open(WD, encoding="utf-8").read()
print(("PASS " if ok else "FAIL ") + "the in-repo watchdog script exists and has main()")
sys.exit(0 if ok else 1)
