#!/usr/bin/env python3
"""78dca7c95306 — the reply voice is a SETTINGS key with a live, human-labelled picker.

THE CASE (operator, 2026-12-19): "la voce fa schifo ... forse basta mettere una voce
femminile migliore sia ita che english? ... mettiamo li le config voice". Two defects
were real:

  1. the picker LABELS were unreadable — `_prettify` split the locale `it_IT` on its own
     `_`, so EVERY installed pack rendered as `It (vits, IT)`: the operator could not
     tell the voices apart nor see the quality;
  2. there was NO way to CHOOSE the reply voice at all — the client always posted
     `voice: ""`, so the language-based auto pick was the only behaviour.

This pin holds the fixed property:
  A) `_prettify` gives a human label per piper/icefall id (speaker + locale + quality);
  B) the `voice.yaml` Settings card carries a `reply_voice` select whose options are
     [value, label] pairs (value = pack id, label = human name) plus an auto choice;
  C) a save lands in the SPARSE overlay, the enum REFUSES a name that is not installed,
     and the shipped file keeps its comments;
  D) `voice.reply_voice()` reports the choice, `voice_tts` synthesises WITH it, and the
     /say route falls back to it for an empty body voice — so the picker is one source;
  E) the Settings select renders [value, label] pairs (the engine-side change that makes
     a machine id + a human name possible at once).

Run: python3 tests/acceptance/78dca7c95306_the_reply_voice_is_a_settings_key_with_a_live_human_labelled_picker_and_the_chosen_pack_speaks_the_reply.py
"""
import json
import os
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
SET = os.path.join(SRC, "longrun", "core", "settings.py")
HTTP = os.path.join(SRC, "longrun", "core", "httpapi.py")
VOICE = os.path.join(SRC, "longrun", "util", "voice.py")
JSSEL = os.path.join(REPO, "webui", "assets", "app", "12-settings.js")

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


# ---- A. the human label -------------------------------------------------------
PROBE = r'''
import sys, json
sys.path.insert(0, %r)
from longrun.util import tts_voices as T
print(json.dumps({
  "riccardo": T._prettify("vits-piper-it_IT-riccardo-x_low"),
  "lessac": T._prettify("vits-piper-en_US-lessac-high"),
  "paola": T._prettify("vits-piper-it_IT-paola-medium"),
  "plain": T._prettify("novoice"),
}))
''' % SRC
r = subprocess.run([sys.executable, "-c", PROBE], capture_output=True, text=True, timeout=120)
check("A0 the prettify probe ran", r.returncode == 0, (r.stderr or "").strip()[:300])
try:
    o = json.loads((r.stdout or "{}").strip().splitlines()[-1])
except Exception:  # noqa: BLE001
    o = {}
check("A1 speaker + locale + quality all reach the label",
      o.get("riccardo") == "Riccardo (it_IT, x_low)", o.get("riccardo"))
check("A2 an English pack reads as its human name",
      o.get("lessac") == "Lessac (en_US, high)", o.get("lessac"))
check("A3 a medium-quality Italian pack reads correctly",
      o.get("paola") == "Paola (it_IT, medium)", o.get("paola"))
check("A4 an unconventional id degrades to a plain title, never an error",
      o.get("plain") == "Novoice", o.get("plain"))
check("A5 the engine words never leak into the label (the old bug)",
      "vits" not in str(o.get("riccardo")).lower() and "(IT)" not in str(o.get("riccardo")),
      o.get("riccardo"))

# ---- B/C. the schema + the write, HERMETIC (temp data home + a fake pack) -----
PROBE2 = r'''
import sys, os, json, tempfile
TMP = tempfile.mkdtemp(prefix="sf-rv-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
PK = os.path.join(TMP, "packs")
os.environ["LONGRUN_TTS_DIR"] = PK
pack = os.path.join(PK, "vits-piper-it_IT-zztest-high")
os.makedirs(pack, exist_ok=True)
open(os.path.join(pack, "model.onnx"), "wb").write(b"\0" * 8)
sys.path.insert(0, %r)
from longrun.core import settings
from longrun.util import voice
secs = [s for s in settings.sections() if s["file"] == "voice.yaml"]
f = [x for x in (secs[0]["fields"] if secs else []) if x["path"] == "reply_voice"]
fo = f[0] if f else {}
r_ok = settings.update({"file": "voice.yaml", "values": {"reply_voice": "vits-piper-it_IT-zztest-high"}})
after = voice.reply_voice()
r_bad = settings.update({"file": "voice.yaml", "values": {"reply_voice": "no-such-pack"}})
overlay = os.path.join(os.environ["LONGRUN_DATA_DIR"], "voice.overlay.yaml")
ov = open(overlay, encoding="utf-8").read() if os.path.isfile(overlay) else ""
print(json.dumps({
  "has_field": bool(fo), "type": fo.get("type"), "options": fo.get("options"),
  "save_ok": r_ok.get("ok"), "save_err": r_ok.get("error"), "after": after,
  "bad_ok": r_bad.get("ok"), "bad_err": r_bad.get("error"),
  "overlay_has": "zztest-high" in ov,
}))
''' % SRC
r2 = subprocess.run([sys.executable, "-c", PROBE2], capture_output=True, text=True, timeout=180)
check("B0 the settings probe ran", r2.returncode == 0, (r2.stderr or "").strip()[:400])
try:
    s = json.loads((r2.stdout or "{}").strip().splitlines()[-1])
except Exception:  # noqa: BLE001
    s = {}
opts = s.get("options") or []
check("B1 the voice card carries a `reply_voice` field", s.get("has_field") is True, s)
check("B2 it is a select", s.get("type") == "select", s.get("type"))
check("B3 options are [value, label] pairs, value a string (id) and label its name",
      bool(opts) and all(isinstance(x, list) and len(x) == 2 and isinstance(x[0], str)
                         and isinstance(x[1], str) for x in opts), opts)
check("B4 an auto choice is offered (empty value, a human label)",
      any(x[0] == "" and x[1] for x in opts if isinstance(x, list)), opts)
check("B5 the installed pack appears with its ID as value and its NAME as label",
      any(isinstance(x, list) and x[0] == "vits-piper-it_IT-zztest-high"
          and x[1] == "Zztest (it_IT, high)" for x in opts), opts)

check("C1 a save of a real pack id is accepted", s.get("save_ok") is True,
      (s.get("save_ok"), s.get("save_err")))
check("C2 the saved choice is live on the next read (no restart)",
      s.get("after") == "vits-piper-it_IT-zztest-high", s.get("after"))
check("C3 it lands in the SPARSE overlay, not the shipped file", s.get("overlay_has") is True)
check("C4 a name that is NOT installed is REFUSED (the enum is the validator)",
      s.get("bad_ok") is False and "must be one of" in str(s.get("bad_err")), s.get("bad_err"))

shipped = ""
try:
    with open(os.path.join(REPO, "config", "voice.yaml"), encoding="utf-8") as fh:
        shipped = fh.read()
except OSError:
    pass
check("C5 the shipped config/voice.yaml keeps its comments and its defaults",
      "# Speech-to-text" in shipped and 'model: ""' in shipped
      and 'reply_voice: ""' in shipped, shipped[:80])

# ---- D. the picker is ONE source: config -> synthesis AND the /say route ------
vsrc = open(VOICE, encoding="utf-8").read() if os.path.isfile(VOICE) else ""
check("D1 voice.py exposes a `reply_voice()` reader",
      "def reply_voice(" in vsrc and "stt_config().get(\"reply_voice\")" in vsrc)
# 2026-12-19 (operator: "use coqui"): the synthesis SEAM is now `voice_reply`, whose ONE
# engine rule picks Coqui XTTS when onboarded and the piper pack otherwise — the pack is
# still chosen by `reply_voice()`, so the picker remains the single source.
check("D2 the reply is synthesised WITH the configured voice",
      "def voice_reply(" in vsrc
      and "tts_voices.synthesise(text, vid or reply_voice(), DATA_DIR)" in vsrc)

http = open(HTTP, encoding="utf-8").read() if os.path.isfile(HTTP) else ""
say = http[http.find('"/api/voice/replies/say"'):]
say = say[:say.find("if path", 5)] if say.find("if path", 5) != -1 else say
check("D3 the /say route falls back to the configured reply voice for an empty body voice",
      "_voice.voice_reply(" in say and 'body.get("voice")' in say
      and 'body.get("text", "")' in say, say[:240])
check("D4 an explicit body voice still overrides the configured one",
      "vid or reply_voice()" in vsrc and "if not vid and" in vsrc, say[:240])

ssrc = open(SET, encoding="utf-8").read() if os.path.isfile(SET) else ""
check("D5 the enum validator reads the VALUE of a pair option (o[0])",
      'o[0] if o else ""' in ssrc and "isinstance(o, (list, tuple))" in ssrc)

# ---- E. the client renders [value, label] pairs -------------------------------
js = open(JSSEL, encoding="utf-8").read() if os.path.isfile(JSSEL) else ""
check("E1 the Settings select understands an [value, label] pair",
      "Array.isArray(o) ? o[0] : o" in js and "Array.isArray(o) ? (o[1]" in js, js[:120])

print()
print("78dca7c95306: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if RESULTS and all(RESULTS) else 1)
