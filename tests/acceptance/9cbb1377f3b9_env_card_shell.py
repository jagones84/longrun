#!/usr/bin/env python3
"""9cbb1377f3b9 — the environment card names the host SHELL DIALECT up front.

Source: the failure register's `shell` tool-error row (measured 2026-11-18,
re-measured 2026-12-01: `fail-shell-tool-error`, 14 events) is dominated by a
dialect mismatch — a POSIX command (`ls`, `printf`) in a cmd/PowerShell shell.
`tools._DIALECT_HINTS` corrects it AFTER the model has already paid the failed
round-trip. The onboarding card (round 168, LangChain "inject context to reduce
the error surface") can prevent it: it now names the shell the host actually
runs. The shell has ONE owner (`osutil.shell_path`, override
`LONGRUN_TERM_SHELL`), so the line never disagrees with what `shell` runs.

What this pins:
  A  the card carries a `shell:` line on a real workspace, naming the shell
  B  the dialect text matches the shell (PowerShell / cmd / POSIX)
  C  no workspace, no card; a big card keeps the shell line
  D  `_shell_line` never raises, and reads the ONE owner

Deterministic: no model, no network, no server.
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from longrun.harness import env_card as ec       # noqa: E402
from longrun.util import osutil as _osutil       # noqa: E402

FAILED = []
CHECKS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" — %s" % (detail,)) if detail else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


def _shell_line_with(value):
    """`ec.shell_line()` computed as if the host shell were `value`."""
    prev = os.environ.get("LONGRUN_TERM_SHELL")
    os.environ["LONGRUN_TERM_SHELL"] = value
    try:
        return ec.shell_line()
    finally:
        if prev is None:
            os.environ.pop("LONGRUN_TERM_SHELL", None)
        else:
            os.environ["LONGRUN_TERM_SHELL"] = prev


def touch(path, body=""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(body)


# ── A · the card carries the shell line ─────────────────────────────────────
WS = tempfile.mkdtemp(prefix="sf-v1398-")
touch(os.path.join(WS, "README.md"))
touch(os.path.join(WS, "src", "app.py"))
card = ec.build(WS)
check("A1 the card carries a `shell:` line", "shell: " in card, card)
_here = os.path.basename(_osutil.shell_path() or "")
check("A2 the line names the host shell's basename", ("shell: " + _here) in card,
      "expected 'shell: %s' — card: %r" % (_here, card))

# ── B · the dialect text matches the shell ──────────────────────────────────
ps = _shell_line_with("powershell.exe")
check("B1 PowerShell is named as PowerShell", "PowerShell syntax" in ps, ps)
check("B2 the PowerShell line names a native command", "Get-ChildItem" in ps, ps)
pwsh = _shell_line_with("pwsh")
check("B3 pwsh is PowerShell too", "PowerShell syntax" in pwsh, pwsh)
cmd = _shell_line_with("cmd.exe")
check("B4 cmd.exe is named as cmd.exe syntax",
      "cmd.exe syntax" in cmd and "dir/type" in cmd, cmd)
posix = _shell_line_with("/bin/bash")
check("B5 a POSIX shell is named POSIX", "POSIX" in posix and "shell: bash" in posix, posix)
dash = _shell_line_with("/usr/bin/dash")
check("B6 dash is POSIX (not bash-only)", "POSIX" in dash and "shell: dash" in dash, dash)

# ── C · boundaries ──────────────────────────────────────────────────────────
check("C1 no workspace, no card",
      ec.build("") == "" and ec.build("/nonexistent-sf-9cbb1377f3b9") == "")
BIG = tempfile.mkdtemp(prefix="sf-v1398-big-")
for i in range(30):
    os.makedirs(os.path.join(BIG, "d%02d" % i), exist_ok=True)
big = ec.build(BIG)
check("C2 a big card keeps the shell line (it sits before the cap)",
      "shell: " in big and len(big) <= ec.MAX_TEXT, big.splitlines()[:3])

# ── D · the ONE owner, and it never raises ──────────────────────────────────
_src = open(ec.__file__, "r", encoding="utf-8").read()
check("D1 the shell comes from the ONE owner",
      "osutil.shell_path" in _src and "shell_capture_max" not in _src)
_orig = _osutil.shell_path


def _boom(*a, **k):
    raise RuntimeError("no shell")


_osutil.shell_path = _boom
try:
    raise_line = ec.shell_line()
finally:
    _osutil.shell_path = _orig
check("D2 a broken shell_path yields no line, never raises", raise_line == "", repr(raise_line))

print("\n%d/%d checks passed" % (len(CHECKS) - len(FAILED), len(CHECKS)))
if FAILED:
    print("FAILED: " + ", ".join(FAILED))
    sys.exit(1)
