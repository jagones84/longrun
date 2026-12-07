#!/usr/bin/env python3
"""68a0a35ad32a — an archive extraction names its output DIR by an option (JAG-510/C13).

`matrix_guard` judged a write target by a command's arguments, but an archive
EXTRACTION names its output directory by an OPTION VALUE: `tar -C <dir>`,
`unzip -d <dir>`, `cpio -D <dir>`, `7z x -o<dir>`. Those commands are not in the
verb tables, so the target dir was invisible and `tar -xf a.tar -C src/longrun`
laid an archive OVER the immutable Nucleous while the gate said OK. The output-
directory option value is now a write target.

What this pins:
  A  an extraction whose output dir is the Nucleous (or an ancestor) is DENIED
  B  extractions into the Matrix zone / /tmp and plain reads are unchanged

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


# ── A · an extraction into the Nucleous (or an ancestor) is closed ──────────
check("A1 `tar -xf a.tar -C <nucleous>` is denied",
      denied("tar -xf a.tar -C src/longrun"))
check("A2 `tar --directory=<nucleous> -xf a.tar` is denied",
      denied("tar --directory=src/longrun -xf a.tar"))
check("A3 `tar -C <nucleous> -xf a.tar` (option first) is denied",
      denied("tar -C src/longrun -xf a.tar"))
check("A4 `unzip a.zip -d <nucleous>` is denied",
      denied("unzip a.zip -d src/longrun"))
check("A5 `cpio -idmv -D <nucleous> < a.cpio` is denied",
      denied("cpio -idmv -D src/longrun < a.cpio"))
check("A6 `7z x a.7z -o<nucleous>` is denied",
      denied("7z x a.7z -osrc/longrun"))
check("A7 `tar -xf a.tar -C src` (an ancestor) is denied",
      denied("tar -xf a.tar -C src"))

# ── B · extractions elsewhere and reads are unchanged ──────────────────────
check("B1 `tar -xf a.tar -C /tmp/out` is allowed",
      allowed("tar -xf a.tar -C /tmp/out"))
check("B2 `unzip a.zip -d src/Matrix/out` (the Matrix zone) is allowed",
      allowed("unzip a.zip -d src/Matrix/out"))
check("B3 `tar -xf a.tar` (extract in cwd, no -C) is allowed",
      allowed("tar -xf a.tar"))
check("B4 `7z x a.7z -o/tmp/out` is allowed", allowed("7z x a.7z -o/tmp/out"))
check("B5 `tar -tf a.tar` (a LIST, no -C) is allowed", allowed("tar -tf a.tar"))
check("B6 the pre-existing `cp -t <nucleous>` form still denies",
      denied("cp -t src/longrun /tmp/a"))

print("\n%d/%d checks passed" % (len(CHECKS) - len(FAILED), len(CHECKS)))
if FAILED:
    print("FAILED: " + ", ".join(FAILED))
    sys.exit(1)
