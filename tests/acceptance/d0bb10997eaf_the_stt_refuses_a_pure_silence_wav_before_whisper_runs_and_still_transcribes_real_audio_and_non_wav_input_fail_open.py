#!/usr/bin/env python3
"""d0bb10997eaf — the STT refuses a pure-silence wav before whisper runs, and still transcribes real audio and non-wav input (fail-open)

WHY: <the measurement that shows the defect>.

Run: python3 tests/acceptance/d0bb10997eaf_the_stt_refuses_a_pure_silence_wav_before_whisper_runs_and_still_transcribes_real_audio_and_non_wav_input_fail_open.py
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
