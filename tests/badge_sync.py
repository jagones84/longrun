#!/usr/bin/env python3
"""Keep README's test count TRUE — write it, never hand-copy it.

Why this exists (2026-12-09): the count was DERIVED (`tests/acceptance/*.py` minus
the battery's own `NON_TESTS`/`SLOW_TESTS`) but PUBLISHED as a hand-written literal
in two places in README.md. Every merge that added an acceptance test reddened
`85d1f310d7b0` C1/C2 until someone opened a worktree to edit two numbers — which
happened twice in one day (1372 -> 1395 -> 1396). A derived number must be
COMPUTED, never typed.

Usage:
  python3 tests/badge_sync.py            # rewrite the badge + prose to the measured count
  python3 tests/badge_sync.py --check    # exit 1 when stale (used by scripts/check.sh)

ONE rule, ONE place: the exclusion lists are READ from `tests/battery.sh` and the
file list is the TRACKED suite (`git ls-files`) — exactly what `85d1f310d7b0` verifies
— so the writer and the pin cannot disagree on what the number means.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_BADGE_RX = re.compile(r"battery-(\d+)%2F\d+%20tests")
_PROSE_RX = re.compile(r"The suite is (\d+)/\d+ tests")


def _sh_list(text, var):
    """The names in a `VAR="a b c"` assignment in tests/battery.sh."""
    m = re.search(r'^%s="([^"]*)"' % var, text, re.MULTILINE)
    return set(m.group(1).split()) if m else set()


def count_tests(repo=REPO):
    """The suite size: TRACKED `tests/acceptance/*.py` minus the battery's exclusions."""
    sh = open(os.path.join(repo, "tests", "battery.sh"), encoding="utf-8").read()
    skip = _sh_list(sh, "NON_TESTS") | _sh_list(sh, "SLOW_TESTS")
    out = subprocess.run(["git", "-C", repo, "ls-files", "tests/acceptance"],
                         capture_output=True, text=True)
    files = [p for p in (out.stdout or "").split() if p.endswith(".py")]
    return len([p for p in files if os.path.basename(p)[:-3] not in skip])


def sync(count, readme_path=None, write=True):
    """Point README's badge AND prose at `count`. Returns (changed, text)."""
    path = readme_path or os.path.join(REPO, "README.md")
    text = open(path, encoding="utf-8").read()
    new = _BADGE_RX.sub("battery-%d%%2F%d%%20tests" % (count, count), text)
    new = _PROSE_RX.sub("The suite is %d/%d tests" % (count, count), new)
    changed = new != text
    if write and changed:
        with open(path, "w", encoding="utf-8") as f:
            f.write(new)
    return changed, new


def main(argv):
    n = count_tests()
    if "--check" in argv:
        changed, _ = sync(n, write=False)
        if changed:
            print("badge STALE: README does not carry the measured count %d" % n)
            print("fix: python3 tests/badge_sync.py")
            return 1
        print("badge in sync (%d tests)" % n)
        return 0
    changed, _ = sync(n)
    print(("badge updated to %d tests" % n) if changed
          else ("badge already in sync (%d tests)" % n))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
