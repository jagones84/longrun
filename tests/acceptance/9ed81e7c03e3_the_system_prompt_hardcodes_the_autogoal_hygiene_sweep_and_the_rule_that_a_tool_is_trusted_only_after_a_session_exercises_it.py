#!/usr/bin/env python3
"""9ed81e7c03e3 — the prompt hardcodes the autogoal sweep + the tool-trust rule

WHY: operator spec Prompt-AI §4 (autogoal sweep: fix clarity/hygiene/
self-coherence, keep every entry point runnable by agents) and Spec-1 §10
(context saving: a tool must be exercised by a SESSION, not trusted by schema)
were only in the operator's global rules, not the harness prompt. This pin
locks both homes in the pure `prompts` module.

Deterministic: the pure `prompts` module, no model, no server.
Run: python3 tests/acceptance/9ed81e7c03e3_*.py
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


RULES = P.RULES_POLICY
ENG = P.ENGINEERING_POLICY

check("A1 RULES_POLICY hardcodes the autogoal hygiene sweep",
      "Autogoal sweep" in RULES)
check("A2 the sweep says fix, not file-and-wait",
      "never file it and wait" in RULES)
check("A3 the sweep keeps every entry point runnable by an agent",
      "runnable by an agent" in RULES)
check("B1 ENGINEERING_POLICY says a tool is trusted only after a session exercises it",
      "SESSION exercises it" in ENG)
check("B2 it names the exercised-by-a-run mechanism",
      "forge.py chat" in ENG)

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
