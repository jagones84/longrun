#!/usr/bin/env python3
"""83264eb8d240 — the completion signal must not read the harness banner as a pass.

Measured live 2026-12-13 (session `dbg-claim`, `1892601bfe72`). The agent ran
`python -m pytest --collect-only -q 2>&1 | tail -5`; `python` did not exist, so
the REAL stdout was `/bin/bash: line 1: python: command not found`. The pipe's
`tail` exited 0, so the observation's first line read
`[shell.exec] exit=0 ok=True backend=terminal sandboxed=False` — and the harness
told the model "The recorded check … passed at step 1". The false "passed" came
from `PASS`'s `\\bok\\b` matching that banner `ok=True`: `detect()` matched the
pass marker against the WHOLE observation, harness metadata included.

The banner is HARNESS metadata (JAG-523), never evidence a check passed — the
module's own docstring says a bare exit code is not enough. This pin locks:

  A  the harness verdict banner is not a pass marker (the live defect)
  B  the command's OWN output still decides (no regression)
  C  a pass sitting next to a nonzero failure/error count is still refused
  D  the banner is stripped from the evidence shown to the model

Deterministic: no model, no network, no server.
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from longrun.harness import completion_signal as cs  # noqa: E402

FAILED = []
CHECKS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" — %s" % (detail,)) if detail else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


BANNER = "[shell.exec] exit=0 ok=True backend=terminal sandboxed=False"


def card(command, output, ok=True, exit_code=0):
    return {"tool": "shell.exec", "args": {"command": command}, "ok": ok,
            "output": output, "exit_code": exit_code}


# ── A · the harness banner is not a pass marker (the measured defect) ────────
_live = card("python -m pytest --collect-only -q 2>&1 | tail -5",
             BANNER + "\nstdout: /bin/bash: line 1: python: command not found\n")
check("A1 a failed check behind a pipe is NOT 'passed'",
      cs.detect([_live])["verified"] is False, cs.detect([_live]))
check("A2 a bare banner (exit 0, no body) is not a pass",
      cs.detect([card("make", BANNER + "\n")])["verified"] is False)
check("A3 the background 'job STARTED' banner is not a pass",
      cs.detect([card("pytest",
                      "[shell.exec] job 12ab STARTED — still running, no exit code yet\n")
                 ])["verified"] is False)
check("A4 text() gives no nudge for the failed check", cs.text(cs.detect([_live])) == "")

# ── B · the command's OWN output still decides (no regression) ───────────────
r = cs.detect([card("pytest -q", BANNER + "\nstdout: 12 passed in 1.2s\n")])
check("B1 a genuine pass in a banner-wrapped observation is verified",
      r["verified"] and r["step"] == 1, r)
check("B2 a genuine pass with NO banner still verifies",
      cs.detect([card("pytest -q", "12 passed in 1.2s")])["verified"])
check("B3 a plain failure is still refused",
      cs.detect([card("pytest", BANNER + "\nstdout: 1 failed, 11 passed\n")])["verified"] is False)

# ── C · a pass next to a nonzero failure/error count is refused ──────────────
check("C1 '1 passed, 10 errors' is not a pass",
      cs.detect([card("pytest", BANNER + "\nstdout: 1 passed, 10 errors\n")])["verified"] is False)
check("C2 '0 failed' is still a pass (a zero count does not veto)",
      cs.detect([card("pytest", BANNER + "\nstdout: 12 passed, 0 failed\n")])["verified"])

# ── D · the evidence shown to the model has no banner ───────────────────────
ev = cs.detect([card("pytest -q", BANNER + "\nstdout: 12 passed\n")])["evidence"]
check("D1 the banner is stripped from the evidence",
      "exit=" not in ev and "ok=" not in ev and "12 passed" in ev, ev)
check("D2 a non-banner line starting with '[' is kept",
      "[INFO" in cs._output_only("[INFO] starting\n" + BANNER + "\n"))

print("\n%d/%d checks passed" % (len(CHECKS) - len(FAILED), len(CHECKS)))
if FAILED:
    print("FAILED: " + ", ".join(FAILED))
    sys.exit(1)
