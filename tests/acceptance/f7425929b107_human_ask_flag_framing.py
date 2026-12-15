#!/usr/bin/env python3
"""f7425929b107 — human.ask also flags operator-needed problems, not only decisions.

WHY: Flag or Proceed (arXiv:2612.18640, 2026-12-11; source
S-2026-12-15-029) — an agent that notices a problem requiring the operator
before it can legitimately continue must flag it instead of finishing
silently. human.ask existed but its description framed it only as an
operator decision, so a flag had no sanctioned door. This pins BOTH
halves: the bounded flag clause is present, and the progress-report ban
survives it. The flag still goes through human_question_problem, so it
must be phrased as a question ending in '?'.

Run: python3 tests/acceptance/f7425929b107_human_ask_flag_framing.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="longrun-human-flag-")
for name, tail in {
    "LONGRUN_DATA_DIR": "data",
    "LONGRUN_CONFIG_DIR": "cfg",
    "LONGRUN_DB": "events.db",
    "LONGRUN_SESSIONS_DIR": "sessions",
    "LONGRUN_GRAPH_DIR": "graphs",
}.items():
    os.environ[name] = os.path.join(TMP, tail)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools.registry import LEGACY_SCHEMAS  # noqa: E402
from longrun.tools.tools import human_question_problem  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


HUMAN = LEGACY_SCHEMAS["human"]
DESC = HUMAN["description"]
LOW = " ".join(DESC.lower().split())
QDESC = HUMAN["properties"]["question"]["description"]
CONFIG = open(os.path.join(REPO, "config", "tools.yaml"), encoding="utf-8").read()
CFG_LOW = " ".join(CONFIG.lower().split())

# ---- A: the bounded flag clause -------------------------------------------
check("A1 flag framing present", "flag" in LOW, DESC)
check("A2 flag BEFORE continuing", "before you continue" in LOW, DESC)
check("A3 conflicting instruction named", "conflict" in LOW, DESC)
check("A4 unlawful / not legitimately completable named",
      "unlawful" in LOW and "legitimately" in LOW, DESC)
check("A5 noticed risk named", "risk" in LOW, DESC)
check("A6 blocker only the operator clears named",
      "only the operator can" in LOW, DESC)
check("A7 instead of finishing silently",
      "instead of finishing silently" in LOW, DESC)

# ---- B: the old framing survives -------------------------------------------
check("B1 operator-decision framing retained",
      "ask the operator to decide" in LOW, DESC)
check("B2 progress-report ban retained",
      "do not use it to report progress or to hand back work you can "
      "finish yourself" in LOW, DESC)

# ---- C: a flag is still a question ('?' gate) ------------------------------
check("C1 '?' requirement surfaced in the schema",
      "'?'" in DESC or "'?'" in QDESC, (DESC, QDESC))
check("C2 a flag statement without '?' is refused",
      "no '?'" in human_question_problem(
          "Flagging a conflicting instruction I cannot complete"))
check("C3 a flag phrased as a question passes",
      human_question_problem(
          "This instruction conflicts with the earlier one — which "
          "should I follow?") == "")

# ---- D: config twin comment synced, one truth ------------------------------
check("D1 config comment carries the flag framing",
      "decide or flag" in CFG_LOW)
check("D2 config comment points at the registry description",
      "registry" in CFG_LOW.split("decide or flag", 1)[-1][:400]
      if "decide or flag" in CFG_LOW else False)

print("\n---")
print("f7425929b107: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
