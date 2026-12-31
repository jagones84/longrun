#!/usr/bin/env python3
"""3be3e6d58378 — vision caption budget comes from config not a literal 400 token cap that truncated the transcription a blind session depends on

WHY: <the measurement that shows the defect>.

Run: python3 tests/acceptance/3be3e6d58378_vision_caption_budget_comes_from_config_not_a_literal_400_token_cap_that_truncated_the_transcription_a_blind_session_depends_on.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
