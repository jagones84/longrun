#!/usr/bin/env python3
"""377903836e1a — --strict flags a missing pin test and an unverified prediction

WHY: the closure protocol demands a `--FIXED` entry carry a guard AND a verified
prediction. Two gaps were open: (i) a `pin:` could name a test that does not exist
on disk — a guard against nothing — and (ii) a `prediction_outcome:` recorded as
`pending`/`refuted` was read but never failed the gate. This pin locks the extended
`--strict` failure set (evidence-gated closure): `forge.py autodebug --strict`
exits 1 on a fixed entry whose pin resolves to no test, or whose recorded
`prediction_outcome` is not `verified`; a clean register exits 0.

Deterministic: register text in a temp dir, the real `forge.py` under an ISOLATED
`LONGRUN_DATA_HOME`, no model, no server, no network.
Run: python3 tests/acceptance/377903836e1a_*.py
"""
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
REAL_PIN = "tests/acceptance/1e5e19dc76ba_a_filed_autodebug_entry_carries_an_in_enum_failure_mode_and_the_distribution_counts_it.py"
TMP = tempfile.mkdtemp(prefix="sf-377903-")
HOME = os.path.join(TMP, "home")
REG = os.path.join(HOME, "autodebug")
os.makedirs(REG, exist_ok=True)
FORGE = os.path.join(REPO, "forge.py")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def entry(name, *, pin=None, outcome=None, pred_exempt=None, closed="2026-12-30 09:00"):
    fm = ["---", "id: " + os.path.splitext(name)[0], "found_at: 2026-12-30 08:00",
          "last_seen: 2026-12-30 08:00", "session: s1 (test)", "task_context: test",
          "category: harness", "severity: medium", "status: fixed", "occurrences: 1",
          "fixed_at: " + closed]
    if pin:
        fm.append("pin: " + pin)
    if pred_exempt:
        fm.append("prediction_exempt: " + pred_exempt)
    if outcome:
        fm.append("prediction_outcome: " + outcome)
    fm += ["---", "# a problem", "## Symptom", "a problem",
           "## Suspected cause", "the wrapper never validates its argument"]
    with open(os.path.join(REG, name), "w", encoding="utf-8") as f:
        f.write("\n".join(fm) + "\n")


def run_strict():
    env = dict(os.environ)
    env["LONGRUN_DATA_HOME"] = HOME
    return subprocess.run([sys.executable, FORGE, "autodebug", "--strict"],
                          cwd=TMP, env=env, capture_output=True, text=True, timeout=180)


def clear():
    for n in os.listdir(REG):
        os.remove(os.path.join(REG, n))


# ---- A: a pin that names a test that does NOT exist -------------------------
entry("20261230-0800-s1-missing-pin--FIXED-20261230.md",
      pin="tests/acceptance/abcdef123456_gone_forever.py",
      pred_exempt="fixture: nothing to predict")
a = run_strict()
check("A1 --strict exits 1 on a --FIXED pin that resolves to no test file",
      a.returncode == 1, a.returncode)
check("A2 it names the missing-pin reason on stderr",
      "does not exist" in (a.stderr or "") or "NO file" in (a.stderr or ""), a.stderr[-300:])

# ---- B: a recorded prediction_outcome that is not verified ------------------
clear()
entry("20261230-0800-s2-pending-pred--FIXED-20261230.md", pin=REAL_PIN, outcome="pending",
      pred_exempt="fixture: the prediction is recorded separately")
b = run_strict()
check("B1 --strict exits 1 on a --FIXED entry recording prediction_outcome: pending",
      b.returncode == 1, b.returncode)
check("B2 it names the unverified-prediction reason on stderr",
      "verified" in (b.stderr or "") or "evidence-gated" in (b.stderr or ""), b.stderr[-300:])

# ---- C: a clean register (real pin, no bad outcome) exits 0 -----------------
clear()
entry("20261230-0800-s3-clean--FIXED-20261230.md", pin=REAL_PIN,
      pred_exempt="fixture: nothing to predict")
c = run_strict()
check("C1 --strict exits 0 when the pin exists and no bad outcome is recorded",
      c.returncode == 0, (c.returncode, c.stderr[-300:]))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) and RESULTS else 1)
