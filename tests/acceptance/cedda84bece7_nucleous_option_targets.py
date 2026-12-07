#!/usr/bin/env python3
"""cedda84bece7 — the Nucleous write guard sees a target hidden behind an OPTION (JAG-510/C8).

The Matrix two-zone guard (`tools/matrix_guard.py`) judges the write TARGETS of a
shell command and fails closed on an unresolvable one. Two write forms defeated the
generic arg scan even though their commands ARE in the tables:

  * `dd of=<path>`  — the output file is a `name=value` argument, so the scanner
    resolved the literal `of=<path>` (a harmless relative name) and let
    `dd if=/tmp/a of=src/longrun/y.py` OVERWRITE the Nucleous (a bypass);
  * `cp -t <dir>` / `mv` / `install --target-directory=<dir>` — the target
    DIRECTORY is an option VALUE, which the "last arg is the target" rule dropped.

Fixed by treating those option values as targets too (adds only DENIES of a
Nucleous path).

What this pins:
  A  the bypasses are now DENIED
  B  legitimate commands are UNCHANGED (writes to /tmp and the Matrix zone,
     a READ of the Nucleous, an unrelated `NAME=value` argument)

Deterministic: no model, no network, no server, no filesystem write.
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from longrun.tools import matrix_guard as mg  # noqa: E402

# The guard is OFF only when the operator flips the DANGEROUS opt-in; force it on so
# the test is deterministic regardless of the live `allow_nucleous_write`.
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


# ── A · the bypasses are closed ─────────────────────────────────────────────
check("A1 `dd of=<nucleous>` is denied",
      denied("dd if=/tmp/a of=src/longrun/y.py"))
check("A2 `dd of=` denied in either order",
      denied("dd of=src/longrun/y.py if=/tmp/a"))
check("A3 `dd of=<tests>` denied (any Nucleous dir)",
      denied("dd of=tests/y.py if=/tmp/a"))
check("A4 `cp -t <nucleous>` is denied",
      denied("cp -t src/longrun /tmp/a"))
check("A5 `mv -t <nucleous>` is denied",
      denied("mv -t src/longrun /tmp/a"))
check("A6 `install -t <nucleous>` is denied",
      denied("install -t src/longrun /tmp/a"))
check("A7 `--target-directory=<nucleous>` is denied",
      denied("cp --target-directory=src/longrun /tmp/a"))

# ── B · legitimate commands are unchanged ──────────────────────────────────
check("B1 `dd of=/tmp` is allowed", allowed("dd if=/dev/zero of=/tmp/x"))
check("B2 reading the Nucleous into /tmp is allowed",
      allowed("dd if=src/longrun/x of=/tmp/y"))
check("B3 `cp -t /tmp` is allowed", allowed("cp -t /tmp/x a"))
check("B4 `cp -t <Matrix>` is allowed (the editable zone)",
      allowed("cp -t src/Matrix a"))
check("B5 `install -t /usr/local/bin` is allowed",
      allowed("install -t /usr/local/bin a"))
check("B6 an unrelated `NAME=value` arg is not a target",
      allowed("make CFLAGS=-O2"))
check("B7 a plain redirect into the Matrix zone is allowed",
      allowed("echo x > src/Matrix/y.py"))
check("B8 `cp a b` (no option) is unchanged", allowed("cp a b"))
check("B9 a plain read is allowed", allowed("cat src/longrun/x.py"))

print("\n%d/%d checks passed" % (len(CHECKS) - len(FAILED), len(CHECKS)))
if FAILED:
    print("FAILED: " + ", ".join(FAILED))
    sys.exit(1)
