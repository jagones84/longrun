#!/usr/bin/env python3
"""3f6b1c2e9a40 — `scripts/new_test.py` must pin the file into the CALLER's checkout.

Register 2026-12-30-1930: `new_test.py` resolved its repo from `__file__` (the
MAIN checkout — a worktree shares the file), so an agent editing in a linked
evolve worktree got its placeholder created UNTRACKED in the shared checkout:
invisible to the worktree's `git status`, `rm` hard-denied, and
NUCLEOUS_PROTECTED blocks any move. The pin must be born in the tree the agent
is editing.

Deterministic: a temp checkout + a temp COPY of the script (nothing is ever
written into the real repo), no model, no server.
Run: python3 tests/acceptance/3f6b1c2e9a40_new_test_creates_the_pin_in_the_callers_worktree_not_the_main_checkout.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPT = os.path.join(REPO, "scripts", "new_test.py")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


tmp = tempfile.mkdtemp(prefix="newtest-cwd-")
work = os.path.join(tmp, "worktree")
os.makedirs(os.path.join(work, "tests", "acceptance"))
# a throwaway COPY of the script inside its own fake repo: the fallback path
# must write THERE, never into the real checkout this test is running in.
fake_repo = os.path.join(tmp, "fake-repo")
os.makedirs(os.path.join(fake_repo, "scripts"))
os.makedirs(os.path.join(fake_repo, "tests", "acceptance"))
fake_script = os.path.join(fake_repo, "scripts", "new_test.py")
shutil.copyfile(SCRIPT, fake_script)


def _run(cwd, script, *extra):
    return subprocess.run([sys.executable, script, *extra, "probe slug for cwd root"],
                          cwd=cwd, capture_output=True, text=True)

# A: invoked FROM a worktree checkout -> the file lands in THAT tree only
r = _run(work, SCRIPT)
here = os.path.join(work, "tests", "acceptance")
made = os.listdir(here) if os.path.isdir(here) else []
check("A1 the pin is created in the caller's checkout",
      r.returncode == 0 and len(made) == 1 and made[0].endswith(".py"),
      (r.returncode, made, r.stderr[-200:]))
# B: the script's OWN repo (the fallback) is untouched by that invocation
fallback_files = os.listdir(os.path.join(fake_repo, "tests", "acceptance"))
check("B1 the script's own checkout is NOT written when the cwd is a checkout",
      fallback_files == [], fallback_files)
# C: invoked from a NON-checkout dir -> the old fallback (the script's own repo)
r2 = _run(tmp, fake_script)
made2 = os.listdir(os.path.join(fake_repo, "tests", "acceptance"))
check("C1 a non-checkout cwd still falls back to the script's own repo",
      r2.returncode == 0 and len(made2) == 1 and made2[0].endswith(".py"),
      (r2.returncode, made2, r2.stderr[-200:]))
check("C2 --print never writes a file",
      _run(work, SCRIPT, "--print").returncode == 0 and len(os.listdir(here)) == 1,
      os.listdir(here))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
