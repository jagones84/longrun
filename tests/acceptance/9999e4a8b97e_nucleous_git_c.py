#!/usr/bin/env python3
"""9999e4a8b97e — a git write with `-C <nucleous>` cannot slip past the Nucleous guard (JAG-510/C10).

`matrix_guard._segment_writes` found a git WRITE by the first non-dash token after
`git` — but a git GLOBAL option that takes a value sits there first: `git -C src/longrun
checkout …` read `src/longrun` as the subcommand, matched no write form, and ran a git
write with its working directory INSIDE the immutable Nucleous. Skipping the option
value to find the REAL subcommand makes the write scan see the `-C` dir and refuse a
Nucleous one.

What this pins:
  A  a git write whose `-C` dir is inside the Nucleous (or whose path arg is) is DENIED
  B  git READS and writes in a non-Nucleous repo (a /tmp repo, the Matrix zone) are allowed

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


# ── A · a git write inside the Nucleous is closed ───────────────────────────
check("A1 `git -C <nucleous> checkout -- .` is denied",
      denied("git -C src/longrun checkout -- ."))
check("A2 `git -C <nucleous> reset --hard` is denied",
      denied("git -C src/longrun reset --hard HEAD"))
check("A3 `git -C ./tests restore .` is denied",
      denied("git -C ./tests restore ."))
check("A4 `git -C <nucleous> clean -fd` is denied",
      denied("git -C src/longrun clean -fd"))
check("A5 `git -c <cfg> -C <nucleous> mv` is denied (two option values)",
      denied("git -c core.pager=cat -C src/longrun mv a b"))
check("A6 a plain `git -C /tmp <write>` that PATHS into the Nucleous is denied",
      denied("git -C /tmp checkout -- src/longrun/x"))
check("A7 the pre-existing plain form still denies",
      denied("git checkout -- src/longrun/y.py"))

# ── B · git reads and non-Nucleous writes are unchanged ─────────────────────
check("B1 `git status` is allowed", allowed("git status"))
check("B2 `git -C <nucleous> status` (a READ) is allowed",
      allowed("git -C src/longrun status"))
check("B3 `git -C <nucleous> log -n1` (a READ) is allowed",
      allowed("git -C src/longrun log -n1"))
check("B4 `git -C <nucleous> diff` (a READ) is allowed",
      allowed("git -C src/longrun diff"))
check("B5 a write in a /tmp repo is allowed", allowed("git -C /tmp checkout -- ."))
check("B6 a write in the Matrix zone is allowed",
      allowed("git -C src/Matrix checkout -- ."))

print("\n%d/%d checks passed" % (len(CHECKS) - len(FAILED), len(CHECKS)))
if FAILED:
    print("FAILED: " + ", ".join(FAILED))
    sys.exit(1)
