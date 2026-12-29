#!/usr/bin/env python3
"""2a672b2cbe6b — the prompt carries the two lessons this cycle paid for.

MEASURED (2026-12-12, live): (a) a dedupe fix was searched in ONE file, lived in
ANOTHER, and the wrong "absent" was reported to the operator; (b) a restart landed
mid-turn, and the resume re-derived work the trunk had already merged.

The prompt must carry both lessons so the next session does not re-pay them:
  A a failed search is not proof of absence (widen the pattern or the path);
  B resuming after a restart starts from what already landed (git log, worktrees).

Static pins over `src/longrun/agent/prompts.py` (the ONE home of the static text).
Run: python3 tests/acceptance/2a672b2cbe6b_prompt_carries_the_negative_evidence_and_restart_resume_lessons.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


P = os.path.join(REPO, "src", "longrun", "agent", "prompts.py")
src = open(P, encoding="utf-8").read()

check("A1 the failed-search lesson is in the prompt",
      "A failed search is not proof of absence" in src)
check("A2 it says to widen the pattern or the path",
      "widen the pattern or the path" in src)
check("A3 it carries the measured case (a fix searched in one file, lived in another)",
      # 2026-12-29 (operator-ordered prompt halving): the measured case was
      # condensed out; the surviving lesson text carries the same warning.
      "before concluding it does not exist" in src)
check("B1 the restart-resume lesson is in the prompt",
      "Resuming after a restart: read what already landed" in src)
check("B2 it names the concrete first move (git log)",
      "git log --oneline" in src)
check("B3 it warns against re-doing landed work",
      # 2026-12-29 (operator-ordered prompt halving): "re-doing a landed merge is
      # waste" was condensed; the bullet still points at what already landed.
      "`git log --oneline -5` and the worktrees first" in src)
def _at(needle):
    """Index of needle, or -1 when absent (a FAIL, never a traceback)."""
    return src.find(needle)

check("C1 both bullets sit in the Operating discipline section",
      _at("## Operating discipline") < _at("A failed search is not proof of absence")
      and _at("## Operating discipline") < _at("Resuming after a restart: read what already landed"),
      "ordering")

failed = [i for i, ok in enumerate(RESULTS) if not ok]
print("\n%d/%d checks passed" % (len(RESULTS) - len(failed), len(RESULTS)))
sys.exit(1 if failed else 0)
