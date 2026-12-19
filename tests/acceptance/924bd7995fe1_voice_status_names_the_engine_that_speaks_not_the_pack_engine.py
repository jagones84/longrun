#!/usr/bin/env python3
"""924bd7995fe1 — voice status names the engine that speaks, not the pack engine

WHY (measured 2026-12-19 on the live service). With Coqui XTTS v2 onboarded
(`tts_engine: xtts`), `POST /api/voice/replies/say` answered `engine: "xtts"` while
`GET /api/voice/status` reported `tts.backend: "sherpa-onnx"` — and the catalogue's
own top-level `engine` key said `sherpa-onnx` too. The status LIED about the live
reply voice: that key named the piper pack family, not the engine that SPEAKS.

THE FIX. "Which engine speaks" is a POLICY with ONE owner, `voice._reply_engine()`
(reads the `tts_engine` key). The status must ask it, and the discovery catalogue must
stop claiming an engine it cannot know. One owner, so the status and `/say` cannot
disagree again.

Run: python3 tests/acceptance/924bd7995fe1_voice_status_names_the_engine_that_speaks_not_the_pack_engine.py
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
          + ((" :: " + str(detail)) if detail and not ok else ""))


# ---- A. the status is answered live -------------------------------------
PROBE = r'''
import sys, json
sys.path.insert(0, %r)
from longrun.util import voice, tts_voices
st = voice.voice_status()
print(json.dumps({
  "tts_backend": (st.get("tts") or {}).get("backend"),
  "stt_backend": (st.get("stt") or {}).get("backend"),
  "reply_engine": voice._reply_engine(),
  "cat": tts_voices.list_voices(),
}))
''' % SRC
r = subprocess.run([sys.executable, "-c", PROBE], capture_output=True, text=True, timeout=300)
check("A0 the status probe ran", r.returncode == 0, (r.stderr or "").strip()[:300])
try:
    o = json.loads((r.stdout or "{}").strip().splitlines()[-1])
except Exception:  # noqa: BLE001
    o = {}

# A1: the status and the ONE owner must agree, whatever the env selects.
check("A1 the status backend IS the reply engine (one owner)",
      bool(o.get("tts_backend")) and o.get("tts_backend") == o.get("reply_engine"),
      {"backend": o.get("tts_backend"), "reply_engine": o.get("reply_engine")})
check("A2 the STT half still names whisper",
      o.get("stt_backend") == "whisper", o.get("stt_backend"))

# ---- B. the catalogue stops claiming an engine it does not own ----------
cat = o.get("cat") or {}
check("B1 the catalogue no longer ships a top-level `engine` claim",
      "engine" not in cat, sorted(cat.keys()))
check("B2 the catalogue still reports what it DISCOVERS",
      "enabled" in cat and "xtts" in cat and "voices" in cat, sorted(cat.keys()))

# ---- C. the source proves the ONE owner, not a second truth -------------
src = open(VOICE, encoding="utf-8").read() if os.path.isfile(VOICE) else ""
_t = src.find("def _tts_status(")
_seg = src[_t:src.find("def voice_status(")] if _t >= 0 else ""
check("C1 _tts_status asks the ONE owner for the backend",
      "_reply_engine()" in _seg, _seg[-200:])
check("C2 _tts_status no longer reads the catalogue's `engine` key",
      'cat.get("engine")' not in _seg)

print()
passed = sum(1 for r in RESULTS if r)
print("924bd7995fe1: %d/%d PASS" % (passed, len(RESULTS)))
sys.exit(0 if passed == len(RESULTS) else 1)
