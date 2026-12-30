#!/usr/bin/env python3
"""a7c19e4d6b02 — GOAL MODE allows a direct answer for a knowledge-only goal.

WHY (autodebug 20261229-2155): the operator asked "tell me what result 3+3" in
AUTONOMOUS GOAL MODE. The prompt mandated todo.write + per-step evidence + a
finish action, so the model burned ~10 python.run calls re-verifying 3+3 (the
stuck-loop guard fired twice) before closing — ~30k tokens for a one-character
answer. Operator: "all this stuff just for a summation????? Why???"

The GOAL MODE wrapper now carries a fast-path clause: a goal answerable from
knowledge alone is answered DIRECTLY in plain prose, with no todo.write, no
tool calls and no re-verification loop.

Pin: the clause is in the live GOAL MODE prompt (source), and the ceremony for
real work is NOT weakened (the todo.write instruction and the GOAL: marker stay).

Run: python3 tests/acceptance/a7c19e4d6b02_goal_mode_allows_a_direct_answer_for_a_knowledge_only_goal_instead_of_todo_ceremony.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
src = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"), encoding="utf-8").read()
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


m = re.search(r"AUTONOMOUS GOAL MODE.*?GOAL: ", src, re.S)
# the wrapper is ONE python string built from adjacent literals: join them so a
# phrase split across source lines still matches.
block = re.sub(r'"\s*\n?\s*"', "", m.group(0)) if m else ""
check("the GOAL MODE wrapper is present", bool(block))
check("it still mandates todo.write + evidence for REAL work",
      "FIRST emit todo.write with 2-8 steps" in block
      and "marking each 'doing' and then 'done' with evidence" in block)
check("it carries the knowledge-only fast path",
      "ANSWERABLE FROM KNOWLEDGE ALONE" in block)
check("the fast path is a DIRECT plain-prose answer",
      "answer it DIRECTLY in plain prose" in block)
check("the fast path skips the todo/tool ceremony",
      "no todo.write, no tool calls, no evidence ceremony" in block)
check("the fast path forbids the re-verification loop that burned 10 calls",
      "Do NOT re-verify a fact you already know" in block)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
