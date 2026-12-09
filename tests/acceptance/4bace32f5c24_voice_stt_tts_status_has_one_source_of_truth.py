#!/usr/bin/env python3
"""4bace32f5c24 — the STT/TTS status must have ONE source of truth.

THE CASE (measured 2026-12-09 on this machine).

    voice.voice_status()  -> tts: {model: "", available: false}
    tts_voices.list_voices() -> enabled: true, voices: [vits-piper-en_US-amy-low,
                                                          vits-piper-it_IT-paola-medium]

Two answers to one question, because `voice_status()` read ONLY the
`LONGRUN_SHERPA_TTS_MODEL` env var while the catalogue DISCOVERS the packs on disk.
The UI therefore greyed out a voice that was installed and working. `voice_tts()`
carried the same env-only gate plus its OWN copy of the sherpa config builder.

THE FIX. The catalogue is the source of truth: `voice_status()` reshapes it, and
`voice_tts()` delegates to it. One discovery, one synthesis.

Run: python tests/acceptance/4bace32f5c24_voice_stt_tts_status_has_one_source_of_truth.py
"""
import json
import os
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
VOICE = os.path.join(SRC, "longrun", "util", "voice.py")
CAT = os.path.join(SRC, "longrun", "util", "tts_voices.py")

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


# ---- A. the two answers AGREE on this machine --------------------------
PROBE = r'''
import sys, json
sys.path.insert(0, %r)
from longrun.util import voice
from longrun.util import tts_voices as T
st = voice.voice_status()
cat = T.list_voices()
print(json.dumps({
  "status_tts": st.get("tts"),
  "status_stt": st.get("stt"),
  "catalogue_enabled": cat.get("enabled"),
  "catalogue_voices": [v["id"] for v in cat.get("voices", [])],
}))
''' % SRC
r = subprocess.run([sys.executable, "-c", PROBE], capture_output=True, text=True, timeout=300)
check("A0 the status probe ran", r.returncode == 0, (r.stderr or "").strip()[:300])
try:
    o = json.loads((r.stdout or "{}").strip().splitlines()[-1])
except Exception:  # noqa: BLE001
    o = {}

stt = o.get("status_stt") or {}
tts = o.get("status_tts") or {}
cat_enabled = o.get("catalogue_enabled")
voices = o.get("catalogue_voices") or []

check("A1 the STT half is still reported", stt.get("backend") == "whisper", stt)
check("A2 the status AGREES with the catalogue",
      tts.get("available") == cat_enabled, [tts.get("available"), cat_enabled])
if voices:
    check("A3 with packs installed the status says available",
          tts.get("available") is True, tts)
    check("A4 the status NAMES an installed voice (not an empty model)",
          bool(tts.get("model")), tts)
else:
    check("A3-A4 no pack installed here — both sides must say so",
          tts.get("available") is False and cat_enabled is False, [tts, cat_enabled])

# ---- B. synthesis works WITHOUT the env var ---------------------------
PROBE2 = r'''
import sys, json
sys.path.insert(0, %r)
from longrun.util import voice
r = voice.voice_tts("Ciao, questa e una prova del riconoscimento vocale.")
print(json.dumps({"error": r.get("error"), "file": r.get("file"),
                  "path": r.get("path"), "seconds": r.get("seconds")}))
''' % SRC
r2 = subprocess.run([sys.executable, "-c", PROBE2], capture_output=True, text=True, timeout=600)
check("B0 the synthesis probe ran", r2.returncode == 0, (r2.stderr or "").strip()[:300])
try:
    o2 = json.loads((r2.stdout or "{}").strip().splitlines()[-1])
except Exception:  # noqa: BLE001
    o2 = {}
if voices:
    check("B1 voice_tts speaks with a DISCOVERED pack (no env var needed)",
          not o2.get("error") and bool(o2.get("file")), o2)
    check("B2 it answers a real wav on disk",
          bool(o2.get("path")) and os.path.isfile(o2.get("path") or ""), o2.get("path"))
else:
    check("B1-B2 no pack installed — the refusal is the honest answer",
          bool(o2.get("error")), o2)

# ---- C. ONE discovery, ONE synthesis ----------------------------------
src = open(VOICE, encoding="utf-8").read() if os.path.isfile(VOICE) else ""
cat = open(CAT, encoding="utf-8").read() if os.path.isfile(CAT) else ""
check("C1 voice_status no longer hardcodes the env-var-only tts dict",
      'tts = {"backend": "sherpa-onnx", "model": SHERPA_TTS_MODEL, "available": False}' not in src)
# The tts half may be derived inline or in a helper — what matters is that WHICHEVER
# code answers it reads the CATALOGUE, not the env var.
_t = src.find("def _tts_status(")
_start = _t if _t >= 0 else src.find("def voice_status(")
check("C2 the code that answers the tts status asks the catalogue",
      _start >= 0 and "tts_voices" in src[_start:src.find("def _detect_lang(")])
check("C3 voice.py no longer builds its OWN sherpa config",
      "OfflineTtsVitsModelConfig" not in src)
check("C4 the catalogue still owns the build",
      "OfflineTtsVitsModelConfig" in cat)
check("C5 voice_tts keeps its {path, file, seconds} contract",
      '"seconds"' in src[src.find("def voice_tts("):])

print()
passed = sum(1 for r in RESULTS if r)
print("4bace32f5c24: %d/%d PASS" % (passed, len(RESULTS)))
sys.exit(0 if passed == len(RESULTS) else 1)
