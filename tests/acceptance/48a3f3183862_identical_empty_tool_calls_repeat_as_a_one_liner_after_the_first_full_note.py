#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (identical empty tool calls repeat as a one-liner after the first full note) — pins wording/structure/call-shape in agent; drift reddens it with the behaviour intact
"""48a3f3183862 — identical empty tool calls repeat as a one-liner after the first full note

WHY: measured 2026-12-09 (session `architect`): EIGHT byte-identical
`[harness] You called evolve.merge but it carried NO arguments …` retries in a
row (events 5577126-5577177), each with `tool.empty_args streak=1`. The
consecutive-failure counter (`_empty_streak`) resets on ANY non-empty call, so a
fail → success → fail → success loop keeps it at 1 forever: the "(Repeated N…)"
suffix never fires and the full ~400-char note re-sends until the step budget
("the limit") dies. The retries are CORRECT (the call IS empty) but fake
economy: same bytes, zero new information.

Contract:
  G1 the FIRST identical empty call keeps the full note (exact template)
  G2 the repeat one-liner names the tool + the missing payload, and is SHORT
  G3 the per-tool counter survives unrelated successes (the measured hole) and
     clears only when that tool arrives WITH a payload
  R1 the stale comment claiming retry dedup suppresses repeats is gone
     (kind="retry" is EXEMPT from inject_repeat_decision by design)

Run: python3 tests/acceptance/48a3f3183862_identical_empty_tool_calls_repeat_as_a_one_liner_after_the_first_full_note.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="emptycap-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
for d in ("cfg", "data"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import agent as A  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


SRC = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
           encoding="utf-8").read()

# ---- G1: first note intact ----
_full = A._empty_call_note("evolve.merge", {}, None)
check("G1 the first empty call keeps the full note with the exact template",
      "NOTHING was executed" in _full and "REQUIRES `name`" in _full
      and '{"action":"tool","tool":"evolve.merge"' in _full, _full[:200])

# ---- G2: the one-liner ----
check("G2 the helper names the missing payload",
      A._empty_missing_names("evolve.merge") == "`name`",
      A._empty_missing_names("evolve.merge"))
check("G3 the helper never raises and degrades gracefully",
      A._empty_missing_names("flurble_xyz") == "its required payload",
      A._empty_missing_names("flurble_xyz"))

# ---- G3: the loop owns a per-tool counter with the right lifetime ----
check("G4 the turn owns a per-tool empty counter",
      "_empty_counts = {}" in SRC, "init missing")
check("G5 repeats name the tool, the missing payload and the EXACT template",
      "empty call #%d this turn" in SRC
      and "Emit exactly: %s" in SRC and "_empty_template(tool)" in SRC,
      "repeat retry lost the template")
# 2026-12-11 (measured: 8 identical `git.note_add {}` retries, muse-spark): the
# repeat used to claim "the required payload was spelled out above and is not
# repeated", which gave the stuck model NO new fact. The template must ride every
# repeat, and the false claim must be gone.
check("G5b the misleading 'spelled out above, not repeated' claim is GONE",
      "spelled out above and is not" not in SRC, "stale claim still present")
check("G6 the counter survives unrelated successes (no reset beside streak)",
      "_empty_counts[tool] = _empty_counts.get(tool, 0) + 1" in SRC,
      "increment missing")
check("G7 the counter clears only when THAT tool arrives with a payload",
      "_empty_counts.pop(tool, None)" in SRC, "clear missing")

# ---- R1: stale comment gone ----
check("R1 no comment still claims retry notes are dedup-suppressed",
      "A byte-identical note is not re-sent" not in SRC,
      "stale dedup claim still present")

print("---")
passed = sum(RESULTS)
print("%d/%d PASS" % (passed, len(RESULTS)))
sys.exit(0 if passed == len(RESULTS) else 1)
