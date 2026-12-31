#!/usr/bin/env python3
"""ea17e431e583 — a worktree battery run must not fake its own failures.

2026-12-31 (operator mandate, Cases 3): `bash tests/battery.sh` inside an evolve
worktree reported `1880/2113 FAIL=233`, and every one of those 233 passed when
run alone. Measured root cause, reproduced here:

  * an evolve worktree is created UNDER the live data home by design —
    `~/.longrun/data/evo-worktrees/<hash>/<branch>`;
  * `tests/home_tripwire` blocks mutations it believes target `~/.longrun`, and it
    decided that with `os.path.abspath(path)` on RELATIVE names too;
  * `shutil.rmtree` calls `os.rmdir(entry.name, dir_fd=…)` with a bare basename,
    so the tripwire resolved it against the CWD — which IS inside `~/.longrun` —
    and blocked a test's own temp tree. 233 pins died in their own cleanup.

The contract: a relative path carries no anchor the audit hook can resolve, so it
is never evidence of a leak; a path inside the tripwire's OWN checkout is not the
operator's data; an ABSOLUTE write into the live home is still refused.

Deterministic: no model, server, network or browser. A subprocess runs with a
throwaway root that mimics the real layout.
"""
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TRIPWIRE_SRC = os.path.join(REPO, "tests", "home_tripwire", "sitecustomize.py")

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + (("  :: " + str(detail)) if detail and not ok else ""))


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


PROBE = r'''
import os, shutil
os.makedirs("scratch", exist_ok=True)
with open("scratch/a.txt", "w") as fh:
    fh.write("x")
try:
    shutil.rmtree("scratch")          # relative name + dir_fd internally
    print("REL_OK")
except RuntimeError:
    print("REL_BLOCKED")
here = os.path.join(os.getcwd(), "self_probe.txt")
try:
    with open(here, "w") as fh:
        fh.write("x")
    os.remove(here)
    print("SELF_OK")
except RuntimeError:
    print("SELF_BLOCKED")
leak = os.path.join(os.environ["FAKE_ROOT"], "leak_probe.txt")
try:
    with open(leak, "w") as fh:
        fh.write("x")
    print("LEAK_ALLOWED")
except RuntimeError:
    print("ABS_BLOCKED")
'''


def _run(root, work, tripwire_dir):
    env = dict(os.environ)
    env.update({"LONGRUN_HOME_TRIPWIRE": "1", "LONGRUN_HOME_TRIPWIRE_ROOT": root,
                "FAKE_ROOT": root, "PYTHONPATH": tripwire_dir})
    return subprocess.run([sys.executable, "-c", PROBE], cwd=work, env=env,
                          capture_output=True, text=True)


def _scenario():
    """A throwaway root laid out like the real one, tripwire INSIDE the worktree."""
    root = tempfile.mkdtemp(prefix="fake-home-")
    work = os.path.join(root, "data", "evo-worktrees", "abc123", "evo-branch")
    tw = os.path.join(work, "tests", "home_tripwire")
    os.makedirs(tw)
    shutil.copyfile(TRIPWIRE_SRC, os.path.join(tw, "sitecustomize.py"))
    return root, work, tw


# --------------------------------------------------------- A: the 233-fail bug ----
root, work, tw = _scenario()
try:
    out = _run(root, work, tw).stdout
    check("A1 a test's own scratch tree inside a worktree under the live home is "
          "NOT blocked (the 233 phantom failures)", "REL_OK" in out, out)
    check("A2 an absolute path inside the tripwire's own checkout is NOT blocked",
          "SELF_OK" in out, out)
    check("A3 the same worktree = an evolve worktree under the live data home",
          work.startswith(os.path.join(root, "data", "evo-worktrees")))
finally:
    shutil.rmtree(root, ignore_errors=True)

# ------------------------------------------------- B: the guard still does its job ----
root, work, tw = _scenario()
try:
    out = _run(root, work, tw).stdout
    check("B1 an ABSOLUTE write into the live home is still REFUSED",
          "ABS_BLOCKED" in out and "LEAK_ALLOWED" not in out, out)
finally:
    shutil.rmtree(root, ignore_errors=True)

# ------------------------------------------------------- C: the shape of the fix ----
SRC = _read(TRIPWIRE_SRC)
check("C1 the guard refuses to guess an anchor for a RELATIVE path",
      "os.path.isabs(raw)" in SRC and "if not os.path.isabs(raw):" in SRC)
check("C2 the guard excludes the checkout the tripwire itself lives in",
      "_SELF" in SRC and "_SELF_PREFIX" in SRC)
check("C3 the protection list and the block are untouched",
      "_MUTATIONS = frozenset" in SRC and "LIVE data home is blocked" in SRC)

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
