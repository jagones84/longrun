#!/usr/bin/env python3
"""fedf90a0cd21 — feedback upgrades applied, never prose-only (2026-12-28).

Operator order: agents kept delivering upgrade *proposals* instead of
applying fixes, because skill report-to-user said "proposes upgrades" /
"a concrete upgrade proposal" and the architect seed asked for
recommendations without applying them. This pin locks the new rule:
a finding with an upgrade is APPLIED in the same turn (evolve/delegate/
autodebug fix) and cited by branch/commit/entry; prose-only proposals
are forbidden as a closing deliverable; if genuinely blocked or
operator-only, state NOT applied + why + what was filed.

Run: python3 tests/acceptance/fedf90a0cd21_feedback_upgrades_applied_never_prose_only.py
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


SKILL = read("skills/core/report-to-user/SKILL.md")
ARCH = read("src/longrun/agent/role_seeds_data/architect.md")

APPLIED = "APPLIED in the same turn"
check("A1 SKILL.md states upgrades are applied in the same turn",
      APPLIED in SKILL)
check("A2 architect.md states upgrades are applied in the same turn",
      APPLIED in ARCH)
check("A3 SKILL.md forbids prose-only proposals",
      "prose-only" in SKILL and "forbidden" in SKILL)
check("A4 SKILL.md requires citing branch/commit/entry",
      "branch/commit/entry" in SKILL)
check("A5 SKILL.md states the blocked/operator-only fallback",
      "NOT applied" in SKILL and "what was filed" in SKILL)
check("B1 SKILL.md no longer instructs a concrete upgrade proposal",
      "concrete upgrade proposal" not in SKILL)
check("B2 SKILL.md frontmatter no longer says proposes upgrades",
      "proposes upgrades" not in SKILL)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
