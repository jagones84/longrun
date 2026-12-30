#!/usr/bin/env python3
"""7c4a91e2b8d0 — architect placeholder imports are used or absent (lint ratchet).

WHY: 2026-12-30 janitor round — scripts/check.sh lint read 307 > baseline 304.
Blame 63780fb4 left three aliased textkit imports in agent/architect.py that
nothing reads (_placeholder_aim_reason delegates to textkit.placeholder_reason).
A dead import is the regression the ratchet exists to catch; removing it pays
the count down (304 -> 301) instead of healing the baseline up.

Pin: the three dead aliases must not sit unused in architect.py (ruff F401 on
that file for those names), and the placeholder guard behaviour they shadowed
must still work through the shared textkit door.

Run: python3 tests/acceptance/7c4a91e2b8d0_janitor_lint_paidown_architect_placeholder_imports_are_live_or_absent.py
"""
import os
import re
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail and not ok else ""))


src = open(os.path.join(REPO, "src/longrun/agent/architect.py"), encoding="utf-8").read()
for alias in ("_PLACEHOLDER_AIM_MARKERS", "_MIN_AIM_CHARS", "_MIN_AIM_WORDS"):
    uses = len(re.findall(r"\b" + alias + r"\b", src))
    check(f"{alias} is absent or read beyond its import line", uses != 1, f"occurrences={uses}")

ruff = subprocess.run(["ruff", "check", "src/longrun/agent/architect.py",
                       "--output-format=concise"],
                      capture_output=True, text=True, cwd=REPO)
hits = [l for l in (ruff.stdout + ruff.stderr).splitlines()
        if "F401" in l and "textkit" in l]
check("ruff reports no F401 for the textkit placeholder imports in architect.py",
      not hits, hits[:3])

from longrun.agent import architect as A  # noqa: E402
check("_placeholder_aim_reason still refuses a placeholder aim",
      bool(A._placeholder_aim_reason("placeholder")))
check("_placeholder_aim_reason still passes a real aim",
      not A._placeholder_aim_reason("fix the parked subagent resume at boot"))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
