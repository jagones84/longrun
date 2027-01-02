#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the subagent reader returns the aim and the reply, INT steps.) — pins wording/structure/call-shape in agent; drift reddens it with the behaviour intact
"""22dd0ddae924 — the subagent reader returns the aim and the reply, INT steps.

WHY (measured 2026-12-09): the durable subagent record (`data/subagents/sub_*.json`)
HAS `goal` (the brief given) and `summary` (the reply) — but `subagent.status()`, the
ONE reader the UI is fed from, cut the aim at 120 chars and dropped the reply, so a
panel could show neither. `steps` is an INT in the record (not a list), so a renderer
doing `len(steps)` would crash; the reader now coerces it once.

Run: python3 tests/acceptance/22dd0ddae924_*.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.agent import subagent as S  # noqa: E402

SRC = open(os.path.join(REPO, "src", "longrun", "agent", "subagent.py"),
           encoding="utf-8").read()

# The from-disk branch (the shape the panel reads after a restart) must carry the
# full aim, the reply and an INT steps.
check("the from-disk reader returns the full goal",
      '"goal": str(rec.get("goal") or "")' in SRC, "subagent.py")
check("the from-disk reader returns the summary (the reply)",
      '"summary": str(rec.get("summary") or "")' in SRC, "subagent.py")
check("the reader coerces steps to an int",
      '"steps": int(rec.get("steps") or 0)' in SRC, "subagent.py")

# And it must not crash on a record whose `steps` is an INT — the measured shape.
rec = {"id": "sub_x", "goal": "do the thing", "summary": "done it",
       "steps": 7, "status": "done", "created": 1.0}

# Exercise the reader against a stubbed record without touching the real store.
import longrun.agent.subagent as _s  # noqa: E402
_orig = _s.load_record
try:
    _s.load_record = lambda sid: rec if sid == "sub_x" else None
    out = _s.status("sub_x")
finally:
    _s.load_record = _orig

check("status() returns the aim and the reply from disk",
      isinstance(out, dict) and out.get("goal") == "do the thing"
      and out.get("summary") == "done it", out)
check("status() returns steps as an int (len() is safe)",
      isinstance(out, dict) and isinstance(out.get("steps"), int),
      (out or {}).get("steps"))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
