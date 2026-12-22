#!/usr/bin/env python3
"""317eb42be3b3 — mid-turn compaction debounce.

WHY: `_trim_midturn` runs before every model call. When trimming this turn's
own entries cannot get under the trigger it invokes the REAL compaction
(`_midturn_compact` -> `compact_session`, a summariser model call). If that
fold is ineffective (nothing compacted, or tokens_after >= input_tokens) the
prompt stays over the limit, so the NEXT round invokes the summariser again —
and again, once per round, burning a model call each time for no shrink.
Measured shape: a turn stuck over the trigger pays one wasted summariser call
per tool round. The debounce counts consecutive ineffective folds per turn
and stops re-invoking the summariser after
_MIDTURN_COMPACT_MAX_INEFFECTIVE (3); an effective fold resets the
counter, so a later genuine overflow in the same turn still compacts.

Contract (source-level, the house style for nested-closure guards):
  A) a per-turn counter `_midturn_ineffective` is initialised to 0 this turn.
  B) `_trim_midturn` only calls `_midturn_compact` while counter < _MIDTURN_COMPACT_MAX_INEFFECTIVE.
  C) an ineffective fold (_midturn_compact_ineffective) increments it.
  D) an effective fold resets it to 0.

Run: python3 tests/acceptance/317eb42be3b3_mid_turn_compaction_debounce_stops_re_invoking_the_summariser_after_consecutive_ineffective_folds.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def src(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


agent = src("src", "longrun", "agent", "agent.py")

check("A per-turn ineffective counter initialised",
      "_midturn_ineffective = 0" in agent
      and "_MIDTURN_COMPACT_MAX_INEFFECTIVE = 3" in agent
      and "def _midturn_compact_ineffective(stats):" in agent)

trim = agent.split("def _trim_midturn():", 1)[-1].split("def _guard_window():", 1)[0]
check("B0 _trim_midturn found", bool(trim.strip()))
check("B summariser call gated on counter < MAX",
      "_midturn_ineffective < _MIDTURN_COMPACT_MAX_INEFFECTIVE" in trim
      and trim.find("_midturn_ineffective < _MIDTURN_COMPACT_MAX_INEFFECTIVE") < trim.find("_midturn_compact(sess"))
check("C ineffective folds increment the counter",
      "_midturn_ineffective += 1" in trim)
check("D an effective fold resets the counter",
      "_midturn_ineffective = 0" in trim.split("_midturn_compact(sess", 1)[-1])

print("\n317eb42be3b3: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
