#!/usr/bin/env python3
"""06758d4d9dc2 — dreaming observational memory observer reflector condenses dated observations

WHY: Longrun had session memory + fact ledger but no background
Observer/Reflector pass and no cross-session Dreaming consolidation
(Mastra OM / Anthropic Dreaming, May 2026). This pins the deterministic half.

Run: python3 tests/acceptance/06758d4d9dc2_dreaming_observational_memory_observer_reflector_condenses_dated_observations.py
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


from longrun.harness.checks import dreaming

tx = [
    {"role": "assistant", "content": "Decided to use bwrap for the sandbox backend.", "ts": "2026-12-13T10:00:00"},
    {"role": "tool", "content": "FAILED: pytest tests/x - 3 errors in sandbox spawn", "ts": "2026-12-13T10:01:00"},
    {"role": "user", "content": "Prefer terse replies, never verbose dumps.", "ts": "2026-12-13T10:02:00"},
    {"role": "assistant", "content": "Shipped the fix and verified the battery is green.", "ts": "2026-12-13T10:03:00"},
    {"role": "assistant", "content": "", "ts": "2026-12-13T10:04:00"},
    "not-a-dict",
]
obs = dreaming.extract_observations(tx)
check("observer keeps 4 dated observations, drops empty/non-dict",
      len(obs["observations"]) == 4, repr(obs))
check("observer classifies decision/failure/preference/state-change",
      sorted(o["kind"] for o in obs["observations"]) == ["decision", "failure", "preference", "state-change"],
      repr([o["kind"] for o in obs["observations"]]))
check("observer text capped at 280 chars",
      all(len(o["text"]) <= 280 for o in obs["observations"]))
check("observer never mutates input", tx[0]["content"].startswith("Decided"))

dup = obs["observations"] + [dict(obs["observations"][0])]
ref = dreaming.reflect(dup)
check("reflector dedupes identical items", ref["merged"] >= 1 and ref["kept"] < len(dup), repr((ref["merged"], ref["kept"])))

many = [{"kind": "fact", "text": "fact %d about routing" % i, "date": "2026-12-%02d" % (i + 1)} for i in range(5)]
ref2 = dreaming.reflect(many)
check("reflector merges older same-kind items and keeps a date range",
      any("date_range" in o for o in ref2["observations"]), repr(ref2))

logs = [
    {"session": "s1", "observations": [{"kind": "failure", "text": "sandbox spawn denied /proc"}, {"kind": "fact", "text": "x"}]},
    {"session": "s2", "observations": [{"kind": "failure", "text": "sandbox spawn denied /proc"}, {"kind": "failure", "text": "other flake"}]},
    {"session": "s3", "observations": [{"kind": "failure", "text": "other flake"}]},
]
con = dreaming.consolidate(logs)
check("dreaming surfaces failures seen in >=2 sessions",
      any(l["sessions"] == 2 and "sandbox" in l["pattern"] for l in con["learnings"]), repr(con))
check("dreaming ignores single-session non-failures",
      all(l["pattern"] != "x" for l in con["learnings"]))
check("dreaming never raises on garbage",
      dreaming.extract_observations(None)["observations"] == []
      and dreaming.reflect(None)["kept"] == 0
      and dreaming.consolidate(None)["learnings"] == [])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
