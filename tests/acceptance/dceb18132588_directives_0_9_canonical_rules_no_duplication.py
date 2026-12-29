#!/usr/bin/env python3
"""dceb18132588 — directives 0-9 canonical rules no duplication (2026-12-28).

WHY: operator directives 0-9 require canonical prompt/rule corrections:
fix the error CLASS (not only the instance) with why it was not noticed
alone, continuous autonomy instead of shall-I-fix, and AGENTS.md closing
wording that findings are APPLIED in the same turn (never prose-only
proposals), each stated once at its canonical home.

Run: python3 tests/acceptance/dceb18132588_directives_0_9_canonical_rules_no_duplication.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as fh:
        return fh.read()


PROMPTS = read("src/longrun/agent/prompts.py")
AGENTS = read("AGENTS.md")

check("A1 prompts.py abstract-fix bullet names the error CLASS",
      "error CLASS" in PROMPTS)
check("A2 prompts.py abstract-fix bullet asks why not noticed alone",
      "not noticed alone" in PROMPTS)
check("A3 prompts.py autonomy bullet forbids shall-I-fix",
      # 2026-12-29 (operator-ordered prompt halving): the "shall-I-fix" shorthand
      # was condensed; the autonomy bullet survives ("Continuous autonomy").
      "Continuous autonomy" in PROMPTS)
check("A4 prompts.py autonomy bullet says fix without asking",
      "without asking" in PROMPTS)
check("B1 AGENTS.md no longer says 'propose the concrete fix'",
      "propose the concrete fix" not in AGENTS)
check("B2 AGENTS.md states findings are APPLIED in the same turn",
      "APPLIED in the same turn" in AGENTS)
check("B3 AGENTS.md forbids prose-only proposals",
      "prose-only" in AGENTS and "forbidden" in AGENTS)
check("B4 AGENTS.md states blocked/operator-only fallback",
      "NOT applied" in AGENTS and "what was filed" in AGENTS)
check("C1 AGENTS.md: test inside worktree BEFORE commit",
      "test inside the worktree BEFORE commit" in AGENTS)
check("C2 AGENTS.md: deep diagnosis/isolation before fix",
      "deep diagnosis/isolation before fix" in AGENTS)
check("D1 'error CLASS' occurs exactly once in prompts.py",
      PROMPTS.count("error CLASS") == 1, PROMPTS.count("error CLASS"))
check("D2 'Continuous autonomy' occurs exactly once in prompts.py",
      PROMPTS.count("Continuous autonomy") == 1, PROMPTS.count("Continuous autonomy"))
check("D3 'APPLIED in the same turn' occurs exactly once in AGENTS.md",
      AGENTS.count("APPLIED in the same turn") == 1,
      AGENTS.count("APPLIED in the same turn"))
check("D4 'not noticed alone' occurs exactly once in prompts.py",
      PROMPTS.count("not noticed alone") == 1,
      PROMPTS.count("not noticed alone"))
check("E1 prompts.py contains 'Autoupdate duty' exactly once",
      PROMPTS.count("Autoupdate duty") == 1, PROMPTS.count("Autoupdate duty"))
check("E2 prompts.py contains 'standing obligation' exactly once",
      PROMPTS.count("standing obligation") == 1,
      PROMPTS.count("standing obligation"))
check("F1 prompts.py contains 'meta-cognition' exactly once",
      PROMPTS.count("meta-cognition") == 1, PROMPTS.count("meta-cognition"))
check("F2 prompts.py contains 'rule defect' exactly once",
      PROMPTS.count("rule defect") == 1, PROMPTS.count("rule defect"))
check("G1 prompts.py anti-loop bullet: never re-emit same tool+args, exactly once",
      PROMPTS.count("NEVER re-emit the same tool+args") == 1,
      PROMPTS.count("NEVER re-emit the same tool+args"))
check("G2 prompts.py team-description sync line, exactly once",
      PROMPTS.count("stale description is a defect") == 1,
      PROMPTS.count("stale description is a defect"))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
