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
check("A2 whisper fallback derives its stop threshold from VOICE_SILENCE_MS",
      "_STT_SILENCE_FRAMES" in VOICE
      and re.search(r"const _STT_SILENCE_FRAMES\s*=\s*Math\.round\(VOICE_SILENCE_MS / 100\)",
                    VOICE) is not None
      and "_sttSilence > _STT_SILENCE_FRAMES" in VOICE)
check("A3 the browser path consumes VOICE_SILENCE_MS",
      re.search(r"setTimeout\(_recSilenceStop,\s*VOICE_SILENCE_MS\)", VOICE) is not None)
check("A4 tooltip names the 8 s window", "8s of silence" in VOICE)
check("A5 help text names the 8 s window", "8 s of silence" in VOICE)

# --- TO SYNC rows: one compact line ---
mrow = re.search(r"function _gitCommitRow\(.*?return '(.*?)';", GIT, re.S)
check("B1 _gitCommitRow emits the gitsync class",
      mrow is not None and "gitsync" in mrow.group(1),
      (mrow.group(1)[:80] if mrow else "row not found"))
check("B2 truncated subject stays readable via title",
      mrow is not None and "gitname\" title=" in mrow.group(1))
mblk = re.search(r"\.gitrow\.gitsync\s+\.gitname\s*\{([^}]*)\}", CSS)
check("B3 sync subject truncates with ellipsis in its own rule",
      mblk is not None and all(k in mblk.group(1)
                               for k in ("white-space: nowrap", "overflow: hidden",
                                         "text-overflow: ellipsis")),
      mblk.group(1)[:120] if mblk else "rule not found")
mrow2 = re.search(r"\.gitrow\.gitsync\s*\{([^}]*)\}", CSS)
_mv = re.search(r"min-height:\s*(\d+)px", mrow2.group(1)) if mrow2 else None
check("B4 sync row min-height is compact (<=24px)",
      _mv is not None and int(_mv.group(1)) <= 24,
      mrow2.group(1)[:120] if mrow2 else "rule not found")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
