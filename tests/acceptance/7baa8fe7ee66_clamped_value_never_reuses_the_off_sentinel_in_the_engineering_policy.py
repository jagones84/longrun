#!/usr/bin/env python3
"""7baa8fe7ee66 — a clamped value never reuses the OFF sentinel (engineering policy)

WHY: the rule "where `0` means 'no ceiling', a computed clamp that can
reach 0 must REFUSE the operation it feeds, never pass the 0 through —
passing it silently uncaps the child" lived in prompts.py
ENGINEERING_POLICY until the 2026-12-29 prompt-halving (commit 7e936781)
condensed it away. The 2027-01-01 semantic audit of the compression
found it nowhere in the live corpus (prompt, core skills, tracked docs,
live tech-spec) — only in an archived handoff — with no pin guarding it,
so it was restored additively to ENGINEERING_POLICY (its original home).

This pin imports the module and asserts on the EVALUATED prompt text
(the outcome agents actually receive), not on source bytes.

Run: python3 tests/acceptance/7baa8fe7ee66_clamped_value_never_reuses_the_off_sentinel_in_the_engineering_policy.py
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


from longrun.agent import prompts  # noqa: E402

eng = prompts.ENGINEERING_POLICY
check("A1 rule lead lives in ENGINEERING_POLICY",
      "A clamped value never reuses the OFF sentinel" in eng)
check("A2 refusal clause present",
      "must REFUSE the operation it feeds" in eng)
check("A3 consequence clause present",
      "silently uncaps the child" in eng)
all_text = "\n".join(v for k, v in vars(prompts).items()
                     if k.isupper() and isinstance(v, str))
check("A4 one home: exactly one occurrence across all prompt constants",
      all_text.count("OFF sentinel") == 1,
      str(all_text.count("OFF sentinel")))
check("A5 not duplicated into SYSTEM_PROMPT",
      "OFF sentinel" not in prompts.SYSTEM_PROMPT)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
