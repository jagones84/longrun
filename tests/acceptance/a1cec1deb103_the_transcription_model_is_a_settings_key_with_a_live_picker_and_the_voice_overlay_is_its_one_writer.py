#!/usr/bin/env python3
"""a1cec1deb103 — the transcription model is a SETTINGS key, live on the next utterance.

THE CASE (operator, 2026-12-18): "devi aggiungere anche il modello da usare per la
trascrizione … small large medium oppure uno … il config sincronizzato con la WebUI
… settings Model".

Which whisper weights the microphone loads was a HARDCODED hardware default
(`voice.default_model_name()`), so the only way to change it was an env var. It is a
config key now (`config/voice.yaml` <- sparse overlay `data/voice.overlay.yaml`, the
house pattern) and Settings ▸ Models renders it as a select whose options are the
weights ACTUALLY installed in the whisper cache.

This pin locks the whole loop:
  A) the schema: a `voice` section in the models panel with a `model` select listing
     the cached weights and a `device` select (auto|cuda|cpu);
  B) the write: POST /api/settings {file: voice.yaml, values: {model}} lands in the
     SPARSE overlay (the shipped file keeps its comments), and an unknown model is
     refused by the enum — never a silent typo;
  C) the read: `voice.resolve_model()` honours the choice on the NEXT call (no
     restart), and a chosen model with no weights on disk does NOT silently fall back
     to a different one.

Run: python3 tests/acceptance/a1cec1deb103_the_transcription_model_is_a_settings_key_with_a_live_picker_and_the_voice_overlay_is_its_one_writer.py
"""
import os
import tempfile

TMP = tempfile.mkdtemp(prefix="sf-stt-cfg-")
# ONE writer, isolated: this pin must never touch the operator's real data home.
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")

import sys  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


from longrun.core import settings  # noqa: E402
from longrun.util import voice  # noqa: E402

# ---- A) the schema ------------------------------------------------------------
secs = [s for s in settings.sections() if s["file"] == "voice.yaml"]
check("A1 a voice.yaml section exists", len(secs) == 1, len(secs))
sec = secs[0] if secs else {}
check("A2 it belongs to the Models panel", sec.get("panel") == "models", sec.get("panel"))
fields = {f["path"]: f for f in (sec.get("fields") or [])}
model_f = fields.get("model") or {}
dev_f = fields.get("device") or {}
check("A3 it carries a `model` select", model_f.get("type") == "select", model_f.get("type"))
opts = list(model_f.get("options") or [])
installed = [m["name"] for m in voice.whisper_models()]
check("A4 an empty option means auto (the hardware default)", "" in opts, opts[:3])
check("A5 the options are the weights installed on THIS machine",
      all(o == "" or o in installed for o in opts)
      and (not installed or any(o in installed for o in opts)),
      (opts, installed))
check("A6 it carries a `device` select limited to auto|cuda|cpu",
      dev_f.get("type") == "select"
      and list(dev_f.get("options") or []) == ["auto", "cuda", "cpu"],
      dev_f.get("options"))

# ---- B) the write: sparse overlay, enum-validated ------------------------------
view = settings.view()
vsec = [s for s in view["sections"] if s["file"] == "voice.yaml"]
check("B1 the Settings view renders it with its live values", bool(vsec), len(vsec))

pick = "small" if "small" in installed else (installed[0] if installed else "small")
r = settings.update({"file": "voice.yaml", "values": {"model": pick, "device": "auto"}})
check("B2 a save through /api/settings is accepted", bool(r.get("ok")), r)

overlay = voice.STT_OVERLAY_PATH
check("B3 the write lands in the SPARSE overlay, not in the shipped file",
      os.path.isfile(overlay) and pick in open(overlay, encoding="utf-8").read(), overlay)
shipped = open(os.path.join(REPO, "config", "voice.yaml"), encoding="utf-8").read()
check("B4 the shipped config/voice.yaml keeps its comments (never rewritten)",
      "# Speech-to-text" in shipped and (pick + ":") not in shipped, shipped[:60])

bad = settings.update({"file": "voice.yaml", "values": {"model": "no-such-whisper"}})
check("B5 an unknown model is REFUSED (the enum is the validator)", not bad.get("ok"),
      bad.get("error"))

# ---- C) the read: the next utterance uses it, no restart ----------------------
check("C1 voice.stt_config() reports the saved choice",
      voice.stt_config(reload=True).get("model") == pick,
      voice.stt_config(reload=True))
resolved = voice.resolve_model()
check("C2 voice.resolve_model() resolves the SAVED pick", bool(resolved)
      and os.path.basename(resolved).replace(".pt", "") == pick, resolved)

# C3/C4: the enum blocks a typo through the form, but the OVERLAY can be edited by
# hand (or a model deleted from the cache after it was chosen). A choice whose
# weights are gone must NOT silently become a different model on the next utterance.
with open(overlay, "w", encoding="utf-8") as _f:
    _f.write("model: gw-not-installed\ndevice: auto\n")
voice.stt_config(reload=True)
got = voice.resolve_model()
check("C3 a pick whose weights are GONE does not silently become another model",
      got == "" or os.path.basename(got).replace(".pt", "") == "gw-not-installed", got)
e = voice.voice_stt(__file__, "it")
check("C4 the unavailable pick is reported BY NAME",
      "error" in e and "gw-not-installed" in str(e.get("error")), e)

print()
print("a1cec1deb103: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if RESULTS and all(RESULTS) else 1)
