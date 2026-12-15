#!/usr/bin/env python3
"""9d8799535dee — no backup files under src/.

WHY: a stale editor backup (src/longrun/model/providers.py.bak-20261207-215144,
44,805 bytes, left 2026-12-07) sat in the main checkout's src/ tree. It was
gitignored (*.bak-*), so git status never showed it and no pin caught it, yet
it is dead source that can be read, grepped or imported by mistake and drifts
from the live module. Backups are scratch, never product (gitevolve,
product-only commits): they must not live under src/ at all, tracked or not.

This pin walks the real src/ tree on disk — not the git index — so an ignored
backup fails it exactly like a tracked one.

Run: python3 tests/acceptance/9d8799535dee_no_backup_files_in_src.py
"""
import fnmatch
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _offenders(pattern):
    found = []
    for dirpath, _dirnames, filenames in os.walk(SRC):
        for name in filenames:
            if fnmatch.fnmatch(name, pattern):
                found.append(os.path.relpath(os.path.join(dirpath, name), REPO))
    return sorted(found)


def main():
    check("src/ exists", os.path.isdir(SRC), SRC)
    for pattern in ("*.bak*", "*.orig", "*~"):
        bad = _offenders(pattern)
        check("no %s files under src/" % pattern, bad == [], ", ".join(bad))
    print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
    return 0 if all(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
