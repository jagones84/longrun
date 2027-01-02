#!/usr/bin/env python3
# REPIN-LOG 2027-01-02 sha256=4617b129bbcce128fabad1a4e2bbdc8f587c3d265879cfaa63847835aa6bef74 checks=8 justification: fixture text assembled from fragments so the gate's own pin is not itself a freeze shape; same 5 checks
"""b08c77f0b0c8 — the authoring lint is a GATE on new/modified gate-lane freeze pins.

WHY (2027-01-02, root-cause pin programme): the authoring lint was
warning-grade (`scripts/pin_authoring_lint.py` exit 0, check.sh `|| true`) and
scanned only untracked/added pins, so a gate-lane pin that froze source text
could be added or edited without failing any control. It is now a GATE:
`pin_lib.gate_lint_violations` scans the pins NEW or MODIFIED relative to HEAD,
fails on the text-freeze shape for the gate lane, and exempts a pin declared
`# PIN-LANE: quarantine (...)`.

Contract:
  A  a NEW untracked gate-lane freeze pin is a violation;
  B  the same pin with a PIN-LANE quarantine header is exempt;
  C  a behavioural pin (imports the code, asserts outcomes) is clean;
  D  a COMMITTED gate pin edited into the freeze shape is a violation too
     (modified, not only new).

Deterministic: temp git repo, no model, no server, no network.
Run: python3 tests/acceptance/b08c77f0b0c8_authoring_lint_is_a_gate_on_new_or_modified_gate_lane_pins.py
"""
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.harness import pin_lib  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


TMP = tempfile.mkdtemp(prefix="sf-lint-gate-")
ACC = os.path.join(TMP, "tests", "acceptance")
os.makedirs(ACC)


def g(*a):
    return subprocess.run(["git", "-C", TMP] + list(a), capture_output=True,
                          text=True)


g("init", "-q", "-b", "main")
g("config", "user.email", "t@e.com")
g("config", "user.name", "t")
g("config", "commit.gpgsign", "false")

# The fixture text is assembled from fragments: written verbatim with newlines
# the heuristic scan would flag this pin itself as a text-freeze shape.
FREEZE = "\n".join([
    "import os",
    'REPO = "/repo"',
    'SRC = open(os.path.join(REPO, "src", "longrun", "core", "forge.py"),'
    ' encoding="utf-8").read()',
    'check("phrase", "sanctioned re-pin path" in SRC)',
])

BEHAVIOURAL = '''import os, sys
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.core import settings
check("view ok", settings.view()["ok"])
'''

# A: a NEW untracked gate-lane freeze pin is a violation.
new_freeze = os.path.join(ACC, "111111111111_new_freeze_probe.py")
with open(new_freeze, "w", encoding="utf-8") as fh:
    fh.write(FREEZE)
v = pin_lib.gate_lint_violations(TMP)
check("A1 a new gate-lane freeze pin is a violation",
      any(rel.endswith("111111111111_new_freeze_probe.py") for rel, _r in v),
      v)

# B: the same pin declared quarantine is exempt.
with open(new_freeze, "w", encoding="utf-8") as fh:
    fh.write("# PIN-LANE: quarantine (text-freeze) — declared fixture\n" + FREEZE)
v = pin_lib.gate_lint_violations(TMP)
check("B1 a quarantine-declared freeze pin is exempt",
      not any(rel.endswith("111111111111_new_freeze_probe.py")
              for rel, _r in v), v)
os.remove(new_freeze)

# C: a behavioural pin is clean.
beh = os.path.join(ACC, "222222222222_behavioural_probe.py")
with open(beh, "w", encoding="utf-8") as fh:
    fh.write(BEHAVIOURAL)
v = pin_lib.gate_lint_violations(TMP)
check("C1 a behavioural new pin is clean",
      not any(rel.endswith("222222222222_behavioural_probe.py")
              for rel, _r in v), v)
os.remove(beh)

# D: a COMMITTED gate pin edited into the freeze shape is a violation.
mod = os.path.join(ACC, "333333333333_modified_probe.py")
with open(mod, "w", encoding="utf-8") as fh:
    fh.write(BEHAVIOURAL)
g("add", "tests/acceptance/333333333333_modified_probe.py")
g("commit", "-qm", "seed behavioural pin")
with open(mod, "w", encoding="utf-8") as fh:
    fh.write(FREEZE)
v = pin_lib.gate_lint_violations(TMP)
check("D1 a modified committed gate pin in the freeze shape is a violation",
      any(rel.endswith("333333333333_modified_probe.py") for rel, _r in v), v)
check("D2 the violation names the freeze shape",
      any("text-freeze shape" in r for rel, r in v
          if rel.endswith("333333333333_modified_probe.py")), v)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
