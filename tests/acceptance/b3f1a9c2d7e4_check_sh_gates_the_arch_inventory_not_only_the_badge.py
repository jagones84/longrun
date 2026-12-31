#!/usr/bin/env python3
"""b3f1a9c2d7e4 - the cheapest gate names BOTH derived artefacts.

WHY (2026-12-31, autodebug 20261231-0905-0996e7480d3f): adding ONE acceptance
file made d7138ea39e81 (arch inventory) RED, but only the full 5-minute battery
said so - `scripts/check.sh` gated the README badge and had ZERO references to
`arch_inventory.py`. The 2-second check now names it.

Run: python3 tests/acceptance/b3f1a9c2d7e4_check_sh_gates_the_arch_inventory_not_only_the_badge.py
"""
import io
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


with io.open(os.path.join(REPO, "scripts", "check.sh"), encoding="utf-8") as f:
    SH = f.read()

check("A1 check.sh runs the arch inventory check",
      "scripts/arch_inventory.py --check" in SH)
check("A2 it is a GATE, not only a message (sets FAIL on a stale tree)",
      'echo "[9/9] arch     : FAIL (docs out of date' in SH
      and SH.count("FAIL=1") >= 5)
check("A3 the badge gate is still there (one step, two derived artefacts)",
      "tests/badge_sync.py --check" in SH and "[9/9] badge" in SH)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
