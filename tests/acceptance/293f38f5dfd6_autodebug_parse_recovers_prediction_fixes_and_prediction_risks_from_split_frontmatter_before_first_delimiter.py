#!/usr/bin/env python3
"""293f38f5dfd6 — autodebug parse recovers prediction_fixes/risks from split frontmatter

WHY: `forge.py autodebug --strict` exited 1 with unpredicted=1 for entry
20261227-1200-bf2683773317-rules-dedup-evolve-impossible--FIXED-20261228.md,
whose prediction_fixes:/prediction_risks: lines sit BEFORE the first `---`
(split frontmatter: a leading block, then the real frontmatter). parse()
read predictions only from fm, while pin:/pin_exempt:/prediction_exempt:
are searched whole-file — so a compliant fix was counted unpredicted.

Run: python3 tests/acceptance/293f38f5dfd6_autodebug_parse_recovers_prediction_fixes_and_prediction_risks_from_split_frontmatter_before_first_delimiter.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.harness.checks import autodebug_register as R  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


SPLIT = """prediction_risks: none expected: skill-text only
prediction_fixes: 20261227-1200-bf2683773317-rules-dedup-evolve-impossible
fix_evidence: merge abc
pin: tests/acceptance/bd12e2fb9f2b_x.py
fixed_by: someone
fixed_at: 2026-12-28 04:10
---
id: 20261227-1200-bf2683773317-rules-dedup-evolve-impossible
found_at: 2026-12-27 12:00
status: fixed
---
# a symptom title
## Symptom
x
"""

NORMAL = """---
id: 20261226-0000-normal-entry
found_at: 2026-12-26 00:00
status: fixed
prediction_fixes: 20261226-0000-normal-entry
prediction_risks: 20261220-other-entry
pin: tests/acceptance/normal.py
fixed_at: 2026-12-27 00:00
---
# normal symptom
## Symptom
y
"""

e1 = R.parse(SPLIT, "20261227-1200-bf2683773317-rules-dedup-evolve-impossible--FIXED-20261228.md")
check("A1 split-frontmatter prediction_fixes recovered",
      e1["prediction_fixes"] == ["20261227-1200-bf2683773317-rules-dedup-evolve-impossible"],
      e1["prediction_fixes"])
check("A2 split-frontmatter prediction_risks recovered",
      e1["prediction_risks"] == ["none expected: skill-text only"], e1["prediction_risks"])
check("A3 split entry is not unpredicted in report",
      R.report([e1])["counts"]["unpredicted"] == 0, R.report([e1])["counts"])

e2 = R.parse(NORMAL, "20261226-0000-normal-entry--FIXED-20261227.md")
check("B1 normal fm prediction_fixes still works",
      e2["prediction_fixes"] == ["20261226-0000-normal-entry"], e2["prediction_fixes"])
check("B2 normal fm prediction_risks still works",
      e2["prediction_risks"] == ["20261220-other-entry"], e2["prediction_risks"])
check("B3 normal entry not unpredicted",
      R.report([e2])["counts"]["unpredicted"] == 0, R.report([e2])["counts"])

# The delimited block is found anywhere in the head, so it wins over a stray
# preamble line; the preamble fallback only fires when the block lacks the key.
BOTH = """prediction_fixes: stray-before-delimiter
---
id: both-entry
status: fixed
prediction_fixes: fm-value
prediction_risks: fm-risk
---
# t
"""
e3 = R.parse(BOTH, "both-entry--FIXED-20261228.md")
check("C1 delimited frontmatter wins over stray preamble",
      e3["prediction_fixes"] == ["fm-value"], e3["prediction_fixes"])

# A prediction mention in the BODY (after the heading) must never satisfy the
# gate — the fallback only scans the preamble before the block.
BODY_ONLY = """---
id: body-only-entry
status: fixed
---
# t
prediction_fixes: body-mention
"""
e4 = R.parse(BODY_ONLY, "body-only-entry--FIXED-20261228.md")
check("D1 body-only prediction mention stays unpredicted",
      R.report([e4])["counts"]["unpredicted"] == 1, R.report([e4])["counts"])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) and RESULTS else 1)
