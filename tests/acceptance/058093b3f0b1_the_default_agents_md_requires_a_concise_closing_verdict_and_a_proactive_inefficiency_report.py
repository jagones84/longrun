#!/usr/bin/env python3
"""058093b3f0b1 — the default AGENTS.md asks for a concise closing verdict AND a
proactive, fix-carrying inefficiency report.

WHY (operator, 2026-12-08, verbatim): "your final message shall be a bit more clear
and concise and also you shall be proactive in noticing inefficacy/inefficiency and
propose the user fix of the codebase itself is valuable. put this in general (any
agent) system prompt please." and "teh token efficinecy matte rnot only the efficacy".

AGENTS.md is the harness GLOBAL default rule set, so a section here reaches every
agent in every project. Before this it said nothing about HOW a turn must close:
an agent could end on narration, bury the verdict, and stay silent about the
waste and the defects it produced or saw — which is exactly the cost the operator
paid for.

Contract:
  A the section exists with the exact heading
  B it demands the verdict WORD (DONE / NOT DONE) and the evidence
  C it demands the ineffICIENCY of the turn be named
  D it demands an APPLIED fix in the same turn, never a prose-only proposal
  E token efficiency is stated as part of the job
  F it sits AFTER '## Non-negotiables' and BEFORE '## Parallel work'

Deterministic and offline: it reads one file and asserts on its text.
Run: python3 tests/acceptance/058093b3f0b1_the_default_agents_md_requires_a_concise_closing_verdict_and_a_proactive_inefficiency_report.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
AGENTS = os.path.join(REPO, "AGENTS.md")

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


with open(AGENTS, encoding="utf-8") as _f:
    BODY = _f.read()

# 2026-12-14: the section heading was renamed when its full format moved into the
# built-in Operating discipline (AGENTS.md now POINTS there). The same rule survives
# under the new heading.
TITLE = "## Closing a turn — verdict first, then evidence"

# ---- A. the section exists, with the exact heading -------------------------
check("A1 the section heading is present verbatim", TITLE in BODY,
      [ln for ln in BODY.splitlines() if ln.startswith("## ")])

_i = BODY.find(TITLE)
_j = BODY.find("\n## ", _i + 1)
SECTION = BODY[_i:(_j if _j != -1 else len(BODY))]

# ---- B-E. the four demands, asserted INSIDE the section -------------------
check("B1 it demands the verdict word",
      "DONE" in SECTION and "NOT DONE" in SECTION)
check("B2 it demands the numbers that prove the verdict",
      "numbers" in SECTION.lower())
check("C1 it names the inefficiency of the turn",
      "inefficien" in SECTION.lower())
check("C2 it names wasted work explicitly",
      "wasted work" in SECTION.lower())
check("D1 it demands an APPLIED fix in the same turn, prose-only forbidden, NOT applied fallback",
      "APPLIED in the same turn" in SECTION
      and "prose-only" in SECTION.lower()
      and "NOT applied" in SECTION)
check("D2 a finding plus its fix is called a deliverable",
      "deliverable" in SECTION.lower())
check("E1 token efficiency is stated as part of the job",
      "token" in SECTION.lower())
check("E2 it names a wasteful repeated command as wasted work",
      # 2026-12-14: the standalone token-efficiency bullet ("never re-run a command
      # whose result you already hold") was folded into the "wasted work" bullet, so
      # the re-run prohibition is asserted through the sentence that now ships it.
      "a repeated tool call" in SECTION.lower()
      and "bought nothing" in SECTION.lower())
check("F0 the section never hides an unfixed defect",
      "open item" in SECTION.lower())

# ---- F. the POSITION is the operator's requested one ----------------------
_nn = BODY.find("## Non-negotiables")
_pw = BODY.find("## Parallel work — one worktree per unit of work")
check("F1 the section sits AFTER '## Non-negotiables'",
      _nn != -1 and _i > _nn, (_nn, _i))
check("F2 the section sits BEFORE '## Parallel work'",
      _pw != -1 and _i < _pw, (_i, _pw))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
