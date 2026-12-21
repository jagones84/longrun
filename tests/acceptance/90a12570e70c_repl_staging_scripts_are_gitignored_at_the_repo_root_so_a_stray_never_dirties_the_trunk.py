#!/usr/bin/env python3
"""90a12570e70c — repl staging scripts are gitignored at the repo root so a stray never dirties the trunk

WHY (autodebug 20261219-1245, measured 2026-12-19): `git status --porcelain`
on the shared checkout showed `?? _repl_f613dd90.py` — a 510-byte battery
launcher a DIFFERENT session's `python.run` had staged in the repo ROOT.
`tools._python` stages the snippet as `_repl_<hex>.py` in the session
workspace and removes it in a `finally`, but a process killed mid-run never
reaches the `finally`: the leftover sits untracked in the root, every later
agent must triage it, and any blanket `git add` can commit it.

PIN: `_repl_*.py` is gitignored AT THE ROOT (the same anchored family as
`/.patch_*.py` and `/.agent-*.py`), so a leftover can neither dirty
`git status` nor ride an accidental commit — while a nested `_repl_*.py`
(a fixture in a subdirectory) stays trackable.

Run: python3 tests/acceptance/90a12570e70c_repl_staging_scripts_are_gitignored_at_the_repo_root_so_a_stray_never_dirties_the_trunk.py
"""
import os
import shutil
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def git(*args):
    return subprocess.run(["git", "-C", REPO] + list(args),
                          capture_output=True, text=True, timeout=60)


if not shutil.which("git"):
    print("SKIP git: not installed")
    sys.exit(0)

p = git("check-ignore", "-v", "_repl_f613dd90.py")
check("a root `_repl_<hex>.py` is gitignored (the incident's exact file)",
      p.returncode == 0 and "_repl_f613dd90.py" in (p.stdout or ""),
      (p.returncode, p.stdout, p.stderr))

p = git("check-ignore", "tests/_repl_fixture.py")
check("a NESTED `_repl_*.py` stays trackable (root-anchored pattern)",
      p.returncode == 1, (p.returncode, p.stdout))

stray = os.path.join(REPO, "_repl_pinprobe.py")
try:
    with open(stray, "w", encoding="utf-8") as fh:
        fh.write("# pin probe: a killed python.run left this behind\n")
    p = git("status", "--porcelain")
    check("a real stray in the root never appears in `git status`",
          "_repl_pinprobe" not in (p.stdout or ""),
          (p.returncode, p.stdout))
finally:
    try:
        os.remove(stray)
    except OSError:
        pass

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
