#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (pin authoring lint flags new text freeze pins — the lint's own pin.) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""pin authoring lint flags new text freeze pins — the lint's own pin.

WHY: the pin-design mandate (2027-01-01) made new pins BEHAVIOURAL by
doctrine and added a heuristic lint (longrun.harness.pin_lib.authoring_lint,
surfaced by scripts/pin_authoring_lint.py and check.sh's pin warnings) that
flags a NEW pin reading src/webui text and asserting membership against it —
the text-freeze shape behind 15 of 21 reds in run 2027-01-01_030636Z. The
lint is warning-grade: it must catch the shape without crying wolf on
behavioural pins or on pins that read their own fixtures. This pin proves
both halves on fixture files.

Run: python3 tests/acceptance/9fb7775c1eaa_pin_authoring_lint_flags_new_text_freeze_pins.py
"""
import os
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


TMP = tempfile.mkdtemp(prefix="sf-pinlint-")


def _fixture(name, body):
    path = os.path.join(TMP, name)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(body)
    return path


FREEZE = _fixture("freeze.py", '''import os
REPO = "/repo"
SRC = open(os.path.join(REPO, "src", "longrun", "core", "forge.py"),
           encoding="utf-8").read()
check("phrase", "sanctioned re-pin path" in SRC)
''')

BEHAVIOURAL = _fixture("behavioural.py", '''import os, sys
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.core import settings
check("view ok", settings.view()["ok"])
''')

FIXTURE_READ = _fixture("fixture_read.py", '''import os
DATA = open(os.path.join(REPO, "tests", "data", "sample.txt")).read()
check("size", len(DATA) > 3)
''')

check("A1 the text-freeze shape is flagged",
      len(pin_lib.authoring_lint(FREEZE)) == 1,
      pin_lib.authoring_lint(FREEZE))
check("A2 a behavioural pin (imports the code, asserts outcomes) is clean",
      pin_lib.authoring_lint(BEHAVIOURAL) == [],
      pin_lib.authoring_lint(BEHAVIOURAL))
check("A3 a pin reading its own fixture (not src/webui) is clean",
      pin_lib.authoring_lint(FIXTURE_READ) == [],
      pin_lib.authoring_lint(FIXTURE_READ))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
