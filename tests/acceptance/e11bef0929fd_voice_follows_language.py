#!/usr/bin/env python3
"""e11bef0929fd — the reply voice follows the LANGUAGE OF THE TEXT, not the first pack found.

A Piper voice is monolingual. With an Italian and an English voice both installed, a
blind `packs[0]` spoke Italian with English phonetics. That is a silent quality bug: the
answer is still produced, so nothing LOOKS broken. These checks pin the pick:

  A) guess_lang separates an Italian sentence from an English one;
  B) an Italian text is spoken by the it_IT pack and an English one by the en_US pack
     (skipped when only one voice is installed — the fallback is then correct by
     necessity, and B4 pins that it does not crash);
  C) an explicit voice id always wins over the guess;
  D) the accentuation-only case is still detected (no function words at all).

Run: python tests/acceptance/e11bef0929fd_voice_follows_language.py
"""
import json
import os
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


PROBE = r'''
import sys, json, tempfile
sys.path.insert(0, %r)
from longrun.util import tts_voices as T
out = {
  "it": T.guess_lang("Ciao, come stai? Questo e un test della voce italiana."),
  "en": T.guess_lang("Hello, how are you? This is a test of the English voice."),
  "accent": T.guess_lang("perche pero gia cosi"),
  "empty": T.guess_lang(""),
  "voices": [v["id"] for v in T.list_voices().get("voices", [])],
}
d = tempfile.mkdtemp()
a = T.synthesise("Ciao operatore, questa e la voce italiana.", "", d)
b = T.synthesise("Hello operator, this is the English voice.", "", d)
out["it_voice"] = a.get("voice") if a.get("ok") else None
out["en_voice"] = b.get("voice") if b.get("ok") else None
first = T.list_voices()["voices"][0]["id"] if T.list_voices().get("voices") else ""
c = T.synthesise("Hello there, the explicit voice must win.", first, d) if first else {}
out["explicit_voice"] = c.get("voice")
out["explicit_ok"] = c.get("ok")
print(json.dumps(out))
''' % SRC

r = subprocess.run([sys.executable, "-c", PROBE], capture_output=True, text=True, timeout=900)
check("A0 the probe ran", r.returncode == 0, (r.stderr or "").strip()[:300])
try:
    o = json.loads((r.stdout or "{}").strip().splitlines()[-1])
except Exception:  # noqa: BLE001
    o = {}

check("A1 Italian text is detected as Italian", o.get("it") == "it", o.get("it"))
check("A2 English text is detected as English", o.get("en") == "en", o.get("en"))
check("A3 empty text stays unguessed (no false pick)", o.get("empty") == "", o.get("empty"))

voices = o.get("voices") or []
has_it = any("it_IT" in v for v in voices)
has_en = any("en_US" in v for v in voices)
if has_it and has_en:
    check("B1 Italian text is spoken by the it_IT voice",
          "it_IT" in str(o.get("it_voice")), o.get("it_voice"))
    check("B2 English text is spoken by the en_US voice",
          "en_US" in str(o.get("en_voice")), o.get("en_voice"))
    check("B3 the two picks are actually DIFFERENT voices",
          o.get("it_voice") != o.get("en_voice"), [o.get("it_voice"), o.get("en_voice")])
else:
    check("B1-B3 only one voice installed — language pick not testable here", True,
          "installed: %s" % (voices or "none"))
if voices:
    check("B4 a single-voice install still synthesises (no crash)",
          o.get("it_voice") is not None or o.get("en_voice") is not None,
          [o.get("it_voice"), o.get("en_voice")])
else:
    # No pack on this host: there is nothing to synthesise WITH, so the fallback
    # cannot be exercised — same skip the B1-B3 branch already takes.
    check("B4 no voice pack installed — synthesis not testable here", True,
          "installed: none")

if voices:
    check("C1 an explicit voice id overrides the guess",
          o.get("explicit_ok") is True and o.get("explicit_voice") == voices[0],
          [o.get("explicit_voice"), voices[:1]])
else:
    check("C1 no voice pack installed — explicit pick not testable here", True,
          "installed: none")

check("D1 accent-only text is still guessed (no function words needed)",
      o.get("accent") == "it", o.get("accent"))

print("\nv1607: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
