#!/usr/bin/env python3
"""f52a2b305d6d — removing/moving an ANCESTOR of the Nucleous is refused (JAG-510/C12).

`matrix_guard` judged a path INSIDE the Nucleous, so writing one file in
`src/longrun/` was refused — while REMOVING the directory that CONTAINS it was
allowed: `rm -rf src` (src/ holds src/longrun), `rm -rf .`, `mv src /tmp` all
destroyed the framework with a single plausible command and the gate said OK.
Deleting the container destroys the subtree, so a REMOVAL / MOVE-AWAY whose
target is the Nucleous or an ANCESTOR of it is now refused. A CREATE under such
an ancestor (`cp x src/`, `touch src/new`) is not a removal and stays allowed.

What this pins:
  A  a removal/move of the Nucleous or an ancestor of it is DENIED
  B  removals elsewhere, Matrix-zone removals and creates under the repo stay allowed

Deterministic: no model, no network, no server.
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from longrun.tools import matrix_guard as mg  # noqa: E402

mg.nucleous_write_unlocked = lambda: False

FAILED = []
CHECKS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" — %s" % (detail,)) if detail else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


def denied(cmd):
    return mg.check_shell_command(cmd)[0] is False


def allowed(cmd):
    return mg.check_shell_command(cmd)[0] is True


# ── A · removing/moving the Nucleous or an ancestor is closed ───────────────
check("A1 `rm -rf src` (src/ holds src/longrun) is denied", denied("rm -rf src"))
check("A2 `rm -rf .` (the repo root) is denied", denied("rm -rf ."))
check("A3 `rm -rf ./src` is denied", denied("rm -rf ./src"))
check("A4 `rm -rf tests/../src` is denied", denied("rm -rf tests/../src"))
check("A5 `rm -rf <abs>/src` is denied",
      denied("rm -rf %s/src" % REPO))
check("A6 `rm -r src webui` (two ancestors) is denied", denied("rm -r src webui"))
check("A7 `rmdir src` is denied", denied("rmdir src"))
check("A8 `mv src /tmp/` (moving the container away) is denied",
      denied("mv src /tmp/"))
check("A9 `mv webui /tmp/w` is denied", denied("mv webui /tmp/w"))
check("A10 `mv src/longrun/y.py /tmp/` (moving a Nucleous file away) is denied",
      denied("mv src/longrun/y.py /tmp/"))
check("A11 `find src -name '*.pyc' -delete` is denied",
      denied("find src -name '*.pyc' -delete"))
check("A12 the pre-existing inside-the-Nucleous removal still denies",
      denied("rm -rf src/longrun/y.py"))

# ── B · removals elsewhere and creates under an ancestor are unchanged ──────
check("B1 `rm -rf /tmp/build` is allowed", allowed("rm -rf /tmp/build"))
check("B2 `rm -rf build dist` (non-ancestor siblings) is allowed",
      allowed("rm -rf build dist"))
check("B3 `rm -rf src/Matrix/x` (the Matrix zone) is allowed",
      allowed("rm -rf src/Matrix/x"))
check("B4 `find /tmp/x -delete` is allowed", allowed("find /tmp/x -delete"))
check("B5 `cp -r src/Matrix /tmp/m` (a copy) is allowed",
      allowed("cp -r src/Matrix /tmp/m"))
check("B6 `mv /tmp/a src/` (a CREATE under an ancestor) is allowed",
      allowed("mv /tmp/a src/"))
check("B7 `touch src/newfile` (a create) is allowed", allowed("touch src/newfile"))
check("B8 `cat src/longrun/y.py` (a read) is allowed",
      allowed("cat src/longrun/y.py"))
check("B9 `ls src` (a read) is allowed", allowed("ls src"))

print("\n%d/%d checks passed" % (len(CHECKS) - len(FAILED), len(CHECKS)))
if FAILED:
    print("FAILED: " + ", ".join(FAILED))
    sys.exit(1)
