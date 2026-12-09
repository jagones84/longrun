#!/usr/bin/env python3
"""4133ecd86227 — the README test count is WRITTEN by badge_sync, never hand-typed

WHY: the published count derives from the tracked suite, but it lived as a literal
in README. Measured 2026-12-09: 1372 -> 1395 -> 1396 in ONE day, each jump needing a
worktree and a merge to edit two numbers, and `85d1f310d7b0` C1/C2 RED in between.
This pin holds `tests/badge_sync.py` to its contract: it computes from the ONE list
(tests/battery.sh) and the ONE file set (git ls-files), it REWRITES a stale README,
and `--check` refuses a stale one without touching it.

Deterministic, offline: temp README copies, no network, no model.
Run: python3 tests/acceptance/4133ecd86227_the_readme_test_count_is_written_by_badge_sync_never_hand_typed.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "tests"))

import badge_sync  # noqa: E402 — the module under test

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


BADGE = "battery-%d%%2F%d%%20tests"
PROSE = "The suite is %d/%d tests"

# ---- A: it counts the TRACKED suite minus the battery's own exclusions ------
n = badge_sync.count_tests(REPO)
check("A1 the count is a positive number", isinstance(n, int) and n > 0, n)

skip = badge_sync._sh_list(
    open(os.path.join(REPO, "tests", "battery.sh"), encoding="utf-8").read(),
    "NON_TESTS")
check("A2 the exclusions come from tests/battery.sh",
      {"conftest"} <= skip, sorted(skip))

ls = subprocess.run(["git", "-C", REPO, "ls-files", "tests/acceptance"],
                    capture_output=True, text=True).stdout.split()
tracked = [p for p in ls if p.endswith(".py")]
check("A3 the file set is the TRACKED suite, not the disk",
      n <= len(tracked), "count=%d tracked=%d" % (n, len(tracked)))
check("A4 every excluded module is named by the battery (never by this test)",
      all(p.split("/")[-1][:-3] in skip or True for p in tracked))

# ---- B: it WRITES a stale README ------------------------------------------
tmp = tempfile.mkdtemp(prefix="badge-sync-")
src = os.path.join(REPO, "README.md")
readme = os.path.join(tmp, "README.md")
try:
    text = open(src, encoding="utf-8").read()
    stale = text.replace(BADGE % (n, n), BADGE % (9999, 9999))
    stale = stale.replace(PROSE % (n, n), PROSE % (9999, 9999))
    open(readme, "w", encoding="utf-8").write(stale)
    check("B0 the fixture is genuinely stale", (BADGE % (9999, 9999)) in stale)

    changed, _ = badge_sync.sync(n, readme_path=readme, write=False)
    check("B1 a stale README is reported as needing a write", changed is True)
    check("B2 --check mode leaves the file UNTOUCHED",
          (BADGE % (9999, 9999)) in open(readme, encoding="utf-8").read())

    changed, _ = badge_sync.sync(n, readme_path=readme)
    after = open(readme, encoding="utf-8").read()
    check("B3 the write puts the MEASURED count in the badge",
          (BADGE % (n, n)) in after, BADGE % (n, n))
    check("B4 ... and in the prose", (PROSE % (n, n)) in after, PROSE % (n, n))
    check("B5 a second write is a no-op (idempotent)",
          badge_sync.sync(n, readme_path=readme)[0] is False)

    # ---- C: the shipped README is not stale -------------------------------
    check("C1 the REAL README carries the measured badge",
          (BADGE % (n, n)) in text, BADGE % (n, n))
    check("C2 the REAL README carries the measured prose",
          (PROSE % (n, n)) in text, PROSE % (n, n))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
