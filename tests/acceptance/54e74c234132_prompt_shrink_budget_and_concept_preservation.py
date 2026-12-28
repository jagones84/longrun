#!/usr/bin/env python3
"""54e74c234132 — prompt shrink budget + concept preservation (2026-12-28).

Operator: the system prompt is too large to apply reliably; shrink the text
WITHOUT deleting information. This pin locks both halves of that contract:
the assembled static prompt stays at or below the shrunk budget, and every
load-bearing concept phrase is still present (a shrink that drops a concept
reds here, never silently).

Run: python3 tests/acceptance/54e74c234132_prompt_shrink_budget_and_concept_preservation.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.agent import prompts as P  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail and not ok else ""))


NAMES = ["SYSTEM_PROMPT", "PMCP_PROMPT", "RULES_POLICY", "MEMORY_POLICY",
         "SKILLS_POLICY", "CHAT_TOOL_PROMPT", "TASK_POLICY", "VERIFY_POLICY",
         "HONESTY_POLICY", "SECURITY_POLICY", "ENGINEERING_POLICY"]
TOTAL = sum(len(getattr(P, n)) for n in NAMES)
BUDGET = 38900  # shrunk 2026-12-28: baseline 39992, tranche1 39168, tranche2 38859
check("A1 assembled static prompt within shrunk budget", TOTAL <= BUDGET,
      "total=%d budget=%d" % (TOTAL, BUDGET))
check("A2 shrink actually happened vs baseline 39992", TOTAL < 39992,
      "total=%d" % TOTAL)

ALL = "\n".join(getattr(P, n) for n in NAMES)
CONCEPTS = [
    "Self-improvement is continuous",
    "Fix the cause, not only the case",
    "sessions.peek",
    "RESET BEFORE DELEGATE",
    "Never fail silently",
    "smallest diff",
    "HOW TO SEARCH",
    "WHERE a new instruction goes",
    "Your task list (MOST IMPORTANT)",
    "blocked is a complete answer",
    "Commit only what the PRODUCT ships",
    "Scratch has ONE home",
]
for i, phrase in enumerate(CONCEPTS, 1):
    check("C%d concept preserved: %s" % (i, phrase), phrase in ALL)

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
