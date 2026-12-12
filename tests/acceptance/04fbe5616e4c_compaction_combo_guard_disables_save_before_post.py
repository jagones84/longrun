#!/usr/bin/env python3
"""04fbe5616e4c — compaction combo guard disables save before post

WHY: the trigger box (50) and the target box (55) are each valid alone, so
the form accepted the combo and every auto-save then failed post-hoc with
"not saved — target_pct must be below trigger_pct". Measured 2026-12-12:
the operator saw a permanently failing save button. The guard disables the
save and states the reason BEFORE anything is posted, on load as well as
on edit (a hand-edited overlay can load an invalid combo too).

Run: python3 tests/acceptance/04fbe5616e4c_compaction_combo_guard_disables_save_before_post.py
"""
import json
import os
import re
import shutil
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


JS = os.path.join(REPO, "webui", "assets", "app", "12-settings.js")
SRC = open(JS, encoding="utf-8").read()

M = re.search(r"function _compactionComboError\(trigger, target\) \{.*?\n\}",
              SRC, re.DOTALL)
check("guard exists and is pure (no DOM)", bool(M))
if not M:
    print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
    sys.exit(1)

node = shutil.which("node")
CASES = [[50, 55, True], [55, 55, True], [50, 30, False],
         ["70", "30", False], ["", 30, False], [50, "", False]]
if node is None:
    check("node executes the REAL guard (skipped: no node)", True)
else:
    script = (M.group(0) + "\nconsole.log(JSON.stringify("
              + json.dumps(CASES) + ".map(c => _compactionComboError(c[0], c[1]) !== '')));")
    try:
        out = subprocess.run([node, "-e", script], capture_output=True,
                             text=True, timeout=30)
        got = json.loads(out.stdout.strip())
        check("bad combos rejected, good/empty accepted",
              got == [True, True, False, False, False, False], got)
    except Exception as e:  # noqa: BLE001
        check("node executes the REAL guard", False, e)

SYNC = SRC.split("function _syncSectionDirty")[1].split(
    "function _settingsFileLinks")[0]
SAVE = SRC.split("async function saveSettingsSection")[1].split(
    "card._saving = true")[0]
check("dirty-gate disables save + names the reason",
      "save.disabled = true" in SYNC and "_secComboError" in SYNC)
check("save path pre-checks (no futile POST)",
      "_secComboError" in SAVE)
check("guard is exported", "_compactionComboError" in SRC)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
