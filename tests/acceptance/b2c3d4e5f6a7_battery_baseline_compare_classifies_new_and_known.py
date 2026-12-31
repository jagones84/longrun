#!/usr/bin/env python3
"""Pin autodebug 20261230-1442: battery baseline compare (NEW FAIL / KNOWN RED)."""
import os, sys
root = os.path.join(os.path.dirname(__file__), "..", "..")
text = open(os.path.join(root, "tests", "battery.sh")).read()
for needle in ["LONGRUN_BATTERY_BASELINE", "NEW FAIL", "KNOWN RED", "baseline:"]:
    assert needle in text, needle
print("PASS battery baseline compare present")
