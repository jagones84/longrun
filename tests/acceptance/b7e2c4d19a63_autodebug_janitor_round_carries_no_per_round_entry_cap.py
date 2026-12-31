#!/usr/bin/env python3
"""b7e2c4d19a63 — the janitor round has NO per-round entry cap.

Operator (2026-12-30), verbatim: "What is the cap? Janitor cap? I don't want
caps; all problems shall be fixed. each janotor session".

The autodebug Triage section used to say "CAP per round: at most 3 entries or
~30 minutes" (and docs/ARCHITECTURE.md repeated it, and the routine R1 aim
said "fix at most 3 entries (or ~30 min)"). A round that stops after three
entries leaves the register growing — the exact dead-register failure the
janitor exists to prevent.

Pin: neither the skill nor the architecture doc may re-introduce the cap, and
both must state the uncapped rule.

Run: python3 tests/acceptance/b7e2c4d19a63_autodebug_janitor_round_carries_no_per_round_entry_cap.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


skill = open(os.path.join(REPO, "skills", "core", "autodebug", "SKILL.md"),
             encoding="utf-8").read()
arch = open(os.path.join(REPO, "docs", "ARCHITECTURE.md"), encoding="utf-8").read()

check("the skill carries no per-round entry cap",
      "CAP per round" not in skill and "at most 3 entries" not in skill)
check("the skill says the cap is NONE / work the queue to exhaustion",
      "Cap: NONE" in skill and "exhaustion" in skill)
check("the architecture doc carries no per-round entry cap",
      "at most 3 entries" not in arch and "~30 minutes ONE at a time" not in arch)
check("the architecture doc states the uncapped rule",
      "no per-round cap" in arch)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
