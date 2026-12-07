#!/usr/bin/env python3
"""1827a16a4ce6 — a nested shell command is scanned as its own command line (JAG-510/C11).

`matrix_guard.check_shell_command` judges a shell command's write TARGETS by
flattening it to whitespace tokens and spacing the redirect operators it finds
OUTSIDE quotes. A nested shell — `sh -c '<code>'`, `bash -c "<code>"` — is a
command line of its OWN, but the guard read the wrapper's argument as plain
tokens: a redirect GLUED to its path (`>src/longrun/y.py`, no space) stayed one
token, matched no `>` and no write form, and the inner shell then ran the write
INSIDE the immutable Nucleous. (The spaced form `> src/…` was already caught,
because the space split the `>` into its own token.)

What this pins:
  A  a nested `sh`/`bash`/`zsh`/`dash -c` command that writes the Nucleous is DENIED
  B  nested reads and non-Nucleous writes, and a plain `-c` with no write, are allowed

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


# ── A · a nested shell write into the Nucleous is closed ────────────────────
check("A1 `sh -c 'echo x ><nucleous>/y.py'` (glued redirect) is denied",
      denied("sh -c 'echo x >src/longrun/y.py'"))
check("A2 `bash -c \"echo x ><nucleous>/y.py\"` (glued, double quotes) is denied",
      denied('bash -c "echo x >src/longrun/y.py"'))
check("A3 `zsh -c 'echo x >><nucleous>/y.py'` (glued append) is denied",
      denied("zsh -c 'echo x >>src/longrun/y.py'"))
check("A4 `dash -c 'echo x > <nucleous>/y.py'` (spaced) is denied",
      denied("dash -c 'echo x > src/longrun/y.py'"))
check("A5 `sh -c 'cd <nucleous> && echo x > y.py'` is denied",
      denied("sh -c 'cd src/longrun && echo x > y.py'"))
check("A6 `sh -c 'rm <nucleous>/y.py'` is denied",
      denied("sh -c 'rm src/longrun/y.py'"))
check("A7 a nested shell NESTED again is denied",
      denied("sh -c \"bash -c 'echo x >src/longrun/y.py'\""))

# ── B · nested reads and non-Nucleous writes are unchanged ──────────────────
check("B1 `sh -c 'echo x >/tmp/y.py'` is allowed", allowed("sh -c 'echo x >/tmp/y.py'"))
check("B2 `bash -c 'echo x ><matrix>/y.py'` is allowed",
      allowed("bash -c 'echo x >src/Matrix/y.py'"))
check("B3 `sh -c 'cat <nucleous>/y.py'` (a READ) is allowed",
      allowed("sh -c 'cat src/longrun/y.py'"))
check("B4 `bash -c 'echo hi'` (no write) is allowed", allowed("bash -c 'echo hi'"))
check("B5 `python3 -c 'print(1)'` is allowed", allowed("python3 -c 'print(1)'"))
check("B6 the plain glued redirect still denies", denied("echo x >src/longrun/y.py"))
check("B7 a nested write in a /tmp cwd-relative path is allowed",
      allowed("sh -c 'echo x >y.py'"))

print("\n%d/%d checks passed" % (len(CHECKS) - len(FAILED), len(CHECKS)))
if FAILED:
    print("FAILED: " + ", ".join(FAILED))
    sys.exit(1)
