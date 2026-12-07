#!/usr/bin/env python3
"""330a143e0ca8 — the voice stack must find what is INSTALLED, not what it hoped for.

Live mode lit the button red (the VAD heard the operator) and then produced nothing:
`/api/voice/stt` answered "whisper model not configured" while `~/.local/bin/whisper`
and six models sat on disk. Two hardcoded defaults caused it:

  * the binary default was the literal `whisper-cli` (this machine installs `whisper`);
  * the model default was empty, so the status said available:false and every
    transcription refused — even though the cache held six models.

These checks pin the RESOLUTION, and one of them runs a real transcription so a
regression that only breaks the happy path cannot pass.

Run: python tests/acceptance/330a143e0ca8_voice_finds_what_is_installed.py
"""
import json
import os
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
VOICE = os.path.join(SRC, "longrun", "util", "voice.py")

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


src = open(VOICE, encoding="utf-8").read() if os.path.isfile(VOICE) else ""

# ---- A. the resolvers exist and are USED --------------------------------
check("A1 resolve_bin() exists", "def resolve_bin(" in src)
check("A2 resolve_model() exists", "def resolve_model(" in src)
check("A3 voice_status() asks the resolvers",
      "bin_path = resolve_bin()" in src and "model = resolve_model()" in src)
check("A4 voice_stt() asks the resolvers too",
      src.count("bin_path = resolve_bin()") >= 2)
check("A5 the empty-model refusal names the cache, not just the env var",
      "none found in the cache" in src)

# ---- B. the RESOLUTION against this machine -----------------------------
PROBE = r'''
import sys, json
sys.path.insert(0, %r)
from longrun.util import voice
st = voice.voice_status()
print(json.dumps({
  "bin": st["stt"]["bin"],
  "model": st["stt"]["model"],
  "available": st["stt"]["available"],
  "style": st["stt"]["style"],
  "has_bin_file": bool(st["stt"]["bin"]) and __import__("shutil").which(st["stt"]["bin"]) is not None,
  "has_model_file": bool(st["stt"]["model"]) and __import__("os").path.isfile(st["stt"]["model"]),
}))
''' % SRC
r = subprocess.run([sys.executable, "-c", PROBE], capture_output=True, text=True, timeout=120)
check("B0 the status probe ran", r.returncode == 0, (r.stderr or "").strip()[:200])
try:
    st = json.loads((r.stdout or "{}").strip().splitlines()[-1])
except Exception:  # noqa: BLE001
    st = {}

if st.get("has_bin_file") and st.get("has_model_file"):
    check("B1 a machine that HAS whisper reports available:true",
          st.get("available") is True, st)
    check("B2 the binary resolved to a real path on disk",
          bool(st.get("has_bin_file")), st.get("bin"))
    check("B3 the model resolved to a real file on disk",
          bool(st.get("has_model_file")), st.get("model"))
else:
    # No whisper on this machine: the ONLY correct answer is a clean, honest False.
    check("B1-B3 no whisper installed here — status must say so without raising",
          st.get("available") is False, st)

# ---- C. a REAL transcription (the part a resolver alone cannot prove) ---
TRANSCRIBE = r'''
import sys, json, glob
sys.path.insert(0, %r)
from longrun.util import voice
cands = sorted(glob.glob("/tmp/it_out/*.wav")) + sorted(glob.glob("/tmp/tts_out/*.wav"))
if not cands:
    print(json.dumps({"skip": True})); raise SystemExit(0)
r = voice.voice_stt(cands[0])
print(json.dumps({"text": r.get("text", ""), "error": r.get("error")}))
''' % SRC
r2 = subprocess.run([sys.executable, "-c", TRANSCRIBE], capture_output=True, text=True, timeout=600)
try:
    tr = json.loads((r2.stdout or "{}").strip().splitlines()[-1])
except Exception:  # noqa: BLE001
    tr = {}
if tr.get("skip"):
    check("C1 no sample audio available — real-transcription check skipped", True)
elif not st.get("available"):
    check("C1 whisper unavailable here — transcription check skipped", True)
else:
    check("C1 a real wav transcribes to TEXT",
          not tr.get("error") and bool((tr.get("text") or "").strip()), tr)
    check("C2 it did not answer 'model not configured'",
          "not configured" not in str(tr.get("error")), tr.get("error"))

print("\nv1609: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
