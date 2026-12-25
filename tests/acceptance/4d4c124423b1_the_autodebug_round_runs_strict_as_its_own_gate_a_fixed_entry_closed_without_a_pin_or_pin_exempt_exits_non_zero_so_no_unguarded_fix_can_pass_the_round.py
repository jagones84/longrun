#!/usr/bin/env python3
"""4d4c124423b1 — the autodebug round's --strict gate: an unguarded --FIXED entry fails it

WHY: the register's close protocol REQUIRES every `--FIXED-` rename to ALSO carry a
`pin:` or `pin_exempt:` line (a fix with no guard is a repair, not a correction).
Nothing enforced it, though: `forge.py autodebug` always exited 0, so a fix closed with
its guard written only in prose (measured live 2026-12-25: three `--FIXED` entries whose
`fix_evidence` named a real pin, but with no `pin:` FIELD) was read as unguarded and no
gate went red. This pin locks the missing enforcement: `--strict` exits non-zero when the
register carries any unguarded `--FIXED` entry, while the DEFAULT stays report-only so the
read every caller already relies on keeps exit 0 (the shipped `forge.py autodebug` card).

Deterministic: register text in a temp dir, the real `forge.py` under an ISOLATED
`LONGRUN_DATA_HOME`, no model, no server, no network. The operator's register is never read.

Run: python3 tests/acceptance/4d4c124423b1_the_autodebug_round_runs_strict_as_its_own_gate_a_fixed_entry_closed_without_a_pin_or_pin_exempt_exits_non_zero_so_no_unguarded_fix_can_pass_the_round.py
"""
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-4d4c12-")
HOME = os.path.join(TMP, "home")
REG = os.path.join(HOME, "autodebug")
os.makedirs(REG, exist_ok=True)
FORGE = os.path.join(REPO, "forge.py")

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def entry(name, *, status="open", severity="low", occurrences=1, category="tool",
          found="2026-12-25 07:15", pin=None, exempt=None, closed_at=None, pred_exempt=None):
    """One register file, shaped like the skill's template (pure text, no writer)."""
    fm = ["---", "id: " + os.path.splitext(name)[0], "found_at: " + found,
          "last_seen: " + found, "session: s1 (test)", "task_context: test",
          "category: " + category, "severity: " + severity, "status: " + status,
          "occurrences: %d" % occurrences]
    if closed_at:
        fm.append("fixed_at: " + closed_at)
    if pin:
        fm.append("pin: " + pin)
    if pred_exempt:
        fm.append("prediction_exempt: " + pred_exempt)
    lines = fm + ["---", "# a problem", "## Symptom", "a problem",
                  "## Suspected cause", "the wrapper never validates its argument"]
    if exempt:
        lines.append("pin_exempt: " + exempt)
    with open(os.path.join(REG, name), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def run(*argv):
    env = dict(os.environ)
    env["LONGRUN_DATA_HOME"] = HOME            # never the operator's register
    return subprocess.run([sys.executable, FORGE, *argv], cwd=TMP, env=env,
                          capture_output=True, text=True, timeout=180)


def clear():
    for name in os.listdir(REG):
        os.remove(os.path.join(REG, name))


# ---- A: a register that carries an UNGUARDED --FIXED entry --------------------
entry("20261224-1000-s1-guarded-pin--FIXED-20261225.md", status="fixed",
      found="2026-12-24 10:00", closed_at="2026-12-25 09:00",
      pin="tests/acceptance/4d4c124423b1_autodebug.py",
      pred_exempt="register fixture: no runtime behaviour to predict")
entry("20261224-1100-s1-guarded-exempt--FIXED-20261225.md", status="fixed",
      found="2026-12-24 11:00", closed_at="2026-12-25 09:00", exempt="one-off env fault",
      pred_exempt="one-off env fault: nothing to predict")
entry("20261224-1200-s1-UNGUARDED--FIXED-20261225.md", status="fixed",
      found="2026-12-24 12:00", closed_at="2026-12-25 09:00")

default = run("autodebug", REG)
check("A1 the DEFAULT read stays report-only (exit 0) with an unguarded fix present",
      default.returncode == 0, default.returncode)
strict = run("autodebug", REG, "--strict")
check("A2 --strict exits non-zero when a --FIXED entry has no pin:/pin_exempt:",
      strict.returncode == 1, strict.returncode)
check("A3 --strict still prints the same card and names the reason on stderr",
      "autodebug register —" in (strict.stdout or "")
      and "pin" in (strict.stderr or ""), (strict.stdout or "")[-300:] + " || "
      + (strict.stderr or "")[-300:])
check("A4 --json still carries the unguarded count under --strict",
      '"unguarded": 1' in run("autodebug", REG, "--json", "--strict").stdout)

# ---- B: a register where EVERY --FIXED entry carries a guard ------------------
clear()
entry("20261224-1000-s1-guarded-pin--FIXED-20261225.md", status="fixed",
      found="2026-12-24 10:00", closed_at="2026-12-25 09:00",
      pin="tests/acceptance/4d4c124423b1_autodebug.py",
      pred_exempt="register fixture: no runtime behaviour to predict")
entry("20261224-1100-s1-guarded-exempt--FIXED-20261225.md", status="fixed",
      found="2026-12-24 11:00", closed_at="2026-12-25 09:00", exempt="one-off env fault",
      pred_exempt="one-off env fault: nothing to predict")
clean = run("autodebug", REG, "--strict")
check("B1 --strict exits 0 when every --FIXED entry carries a pin or pin_exempt",
      clean.returncode == 0, (clean.stdout or "")[-300:])
check("B2 the card reads a clean guard column",
      "NO PIN — protocol violated" not in (clean.stdout or ""), (clean.stdout or "")[-300:])

# ---- C: an --OBSOLETE close never needs a pin --------------------------------
clear()
entry("20261224-1300-s1-obsolete--OBSOLETE-20261225.md", status="obsolete",
      found="2026-12-24 13:00")
check("C1 an --OBSOLETE-only register is clean under --strict (a reason, not a pin)",
      run("autodebug", REG, "--strict").returncode == 0)

# ---- D: an empty register is the healthy state -------------------------------
clear()
check("D1 an empty register is clean under --strict (silence is the healthy state)",
      run("autodebug", REG, "--strict").returncode == 0)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) and RESULTS else 1)
