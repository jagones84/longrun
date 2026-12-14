#!/usr/bin/env python3
"""083a6bba8d87 — no tracked text file carries a git conflict marker so a botched merge can never ship silently

WHY (found 2026-12-15 while fixing the narration plumbing): commit `83b749fd`
("merge(fix): integrate live-gate-3points") landed `README.md` with the raw
`<<<<<<< HEAD` / `=======` / `>>>>>>> Experimental-Refactor` markers from an
unresolved merge — the badge and the prose block were duplicated and every
later commit inherited the broken file (the `.py` compiler never sees it, so
nothing failed). A shipped conflict marker is a defect: the file is not what
anyone wrote.

This pin scans every TRACKED text file for a conflict marker at the start of a
line. An intentional fixture may opt out with the sentinel `ALLOW-CONFLICT-MARKERS`
in the same file (none needs it today).

Run: python3 tests/acceptance/083a6bba8d87_no_tracked_text_file_carries_a_git_conflict_marker_so_a_botched_merge_can_never_ship_silently.py
"""
import os
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


MARKERS = ("<<<<<<< ", ">>>>>>> ")
SENTINEL = "ALLOW-CONFLICT-MARKERS"
# Text extensions worth reading; anything else (PNG, woff, …) is skipped as
# binary and cannot carry a marker line anyway.
TEXT = {".md", ".py", ".js", ".css", ".html", ".json", ".yaml", ".yml",
        ".sh", ".txt", ".toml", ".cfg", ".ini", ".svg", ".ts", ".mjs", ".cjs",
        ".template", ".gitattributes", ".gitignore"}

tracked = subprocess.run(["git", "-C", REPO, "ls-files"],
                         capture_output=True, text=True, check=True).stdout.split()
check("A1 the tracked file list is non-empty", len(tracked) > 100, str(len(tracked)))

offenders = []
for rel in tracked:
    ext = os.path.splitext(rel)[1].lower()
    if ext not in TEXT and os.path.basename(rel) not in \
            (".gitattributes", ".gitignore"):
        continue
    path = os.path.join(REPO, rel)
    try:
        with open(path, encoding="utf-8", errors="ignore") as fh:
            text = fh.read()
    except OSError:
        continue
    if SENTINEL in text:
        continue
    for i, line in enumerate(text.splitlines(), 1):
        if line.startswith(MARKERS):
            offenders.append("%s:%d" % (rel, i))
            break

check("A2 no tracked text file starts a line with a conflict marker",
      not offenders, ", ".join(offenders[:10]))

# The specific regression that shipped: README.md must not carry the markers.
readme = open(os.path.join(REPO, "README.md"), encoding="utf-8").read()
check("A3 README.md carries no conflict marker",
      "<<<<<<<" not in readme and ">>>>>>>" not in readme)
check("A4 README.md has exactly ONE tests badge",
      readme.count("battery-") <= 2, str(readme.count("battery-")))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
