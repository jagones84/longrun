#!/usr/bin/env python3
"""4ddacbd2926d — a `~` citation expands to a real absolute path (goal artefact check).

WHY: `_check_artifacts` reported `n102 cites ~/.longrun/data/goals/x.json (not found)`
for a REAL file, so the goal could never verify. `_path_candidate` now expands a leading
`~` with `os.path.expanduser`, so every caller gets the real absolute path.

Run: python3 tests/acceptance/4ddacbd2926d_a_tilde_citation_expands_to_an_absolute_home_path_in_the_goal_path_candidate.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-c-tilde-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "config")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.makedirs(os.environ["LONGRUN_DATA_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.plan import goal  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


home = os.path.expanduser("~")

r = goal._path_candidate("~/.longrun/data/goals/x.json")
check("C1 a `~` citation is expanded, not left literal",
      bool(r) and not r.startswith("~"), r)
check("C2 it starts with the expanded home", bool(r) and r.startswith(home), r)
check("C3 it is absolute", bool(r) and os.path.isabs(r), r)

# A line reference inside a `~` path is still stripped, then expanded.
r2 = goal._path_candidate("~/proj/run.py:46-47")
check("C4 a `~` path with a line ref is expanded and the ref stripped",
      bool(r2) and not r2.startswith("~") and r2.startswith(home)
      and not r2.endswith(":46-47"), r2)

# A non-path citation (a command) is still NOT judged (logic untouched).
check("C5 a shell command is still not a path claim",
      goal._path_candidate("git log -1 --format=%H") == "",
      goal._path_candidate("git log -1 --format=%H"))

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
