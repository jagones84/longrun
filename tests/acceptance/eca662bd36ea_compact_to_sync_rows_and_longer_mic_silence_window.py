#!/usr/bin/env python3
"""eca662bd36ea — TO SYNC rows are compact single lines; mic silence window is 8 s.

WHY (operator, 2026-12-18, phone screenshot): the TO SYNC commit list eats the
panel — each row wraps to 3 lines. And the mic cuts off before a spoken comment
is finished — 3 s of silence is too short for a natural pause.
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


with open(os.path.join(REPO, "webui/assets/app/07-voice.js"), encoding="utf-8") as fh:
    VOICE = fh.read()
with open(os.path.join(REPO, "webui/assets/app/20-git.js"), encoding="utf-8") as fh:
    GIT = fh.read()
with open(os.path.join(REPO, "webui/assets/app.css"), encoding="utf-8") as fh:
    CSS = fh.read()

# --- mic: 8 s window on both capture paths ---
m = re.search(r"const VOICE_SILENCE_MS\s*=\s*(\d+)", VOICE)
check("A1 VOICE_SILENCE_MS is 8000", m and int(m.group(1)) == 8000,
      m.group(0) if m else "missing")
m2 = re.search(r"if\s*\(_sttSilence\s*>\s*(\d+)\)\s*_sttFallbackStop\(\)", VOICE)
check("A2 whisper fallback stops after ~8 s of silence (80 frames)",
      m2 and int(m2.group(1)) == 80, m2.group(0) if m2 else "missing")
check("A3 tooltip names the 8 s window", "8s of silence" in VOICE)
check("A4 help text names the 8 s window", "8 s of silence" in VOICE)

# --- TO SYNC rows: one compact line ---
check("B1 _gitCommitRow marks sync rows", "gitsync" in GIT)
check("B2 sync rows are single-line truncated",
      re.search(r"\.gitrow\.gitsync\s+\.gitname", CSS) is not None
      and "text-overflow: ellipsis" in CSS)
check("B3 sync row min-height is compact (<=20px)",
      re.search(r"\.gitrow\.gitsync\s*\{[^}]*min-height:\s*20px", CSS) is not None)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
