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
# HERMETIC: a temp whisper cache with exactly two fake weights, so the pin never
# depends on what happens to be installed on the machine that runs it.
CACHE = os.path.join(TMP, "whisper-cache")
os.makedirs(CACHE, exist_ok=True)
for _n, _b in (("small", 4000), ("base", 2000)):
    with open(os.path.join(CACHE, _n + ".pt"), "wb") as _f:
        _f.write(b"\0" * _b)
os.environ["WHISPER_CACHE"] = CACHE
os.environ.pop("LONGRUN_WHISPER_MODEL", None)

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
check("A5 the options are EXACTLY the weights in the cache (nothing invented)",
      sorted(o for o in opts if o) == sorted(installed)
      and "small" in opts and "large-v3" not in opts,
      (opts, installed))
check("A6 it carries a `device` select limited to auto|cuda|cpu",
      dev_f.get("type") == "select"
      and list(dev_f.get("options") or []) == ["auto", "cuda", "cpu"],
      dev_f.get("options"))

# ---- B) the write: sparse overlay, enum-validated ------------------------------
view = settings.view()
vsec = [s for s in view["sections"] if s["file"] == "voice.yaml"]
check("B1 the Settings view renders it with its live values", bool(vsec), len(vsec))

pick = "small"
r = settings.update({"file": "voice.yaml", "values": {"model": pick, "device": "auto"}})
check("B2 a save through /api/settings is accepted", bool(r.get("ok")), r)

overlay = voice.STT_OVERLAY_PATH
check("B3 the write lands in the SPARSE overlay, not in the shipped file",
      os.path.isfile(overlay) and pick in open(overlay, encoding="utf-8").read(), overlay)
shipped = open(os.path.join(REPO, "config", "voice.yaml"), encoding="utf-8").read()
check("B4 the shipped config/voice.yaml keeps its comments (never rewritten)",
      "# Speech-to-text" in shipped and ('model: ""') in shipped
      and ("model: " + pick) not in shipped, shipped[:60])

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

# ---- D) the worker restarts on a MODEL or DEVICE change, and only then ----------
from longrun.util import stt_worker  # noqa: E402


class _StubWorker:
    def __init__(self, model, device):
        self.model, self.device = model, device
        self.stopped = 0
        self.transcriptions = 0

    def stop(self):
        self.stopped += 1

    def transcribe(self, wav, lang, timeout=120.0):
        self.transcriptions += 1
        return "ok"


_built = []


def _fake_get_worker(model, device="auto"):
    # mirror the REAL _get_worker contract: an existing worker is REUSED
    if stt_worker._WORKER is not None:
        return stt_worker._WORKER
    w = _StubWorker(model, device)
    _built.append(w)
    stt_worker._WORKER = w
    return w


_real_get = stt_worker._get_worker
_real_worker = stt_worker._WORKER
try:
    stt_worker._get_worker = _fake_get_worker
    stt_worker._WORKER = None
    wav = os.path.join(TMP, "x.wav")
    with open(wav, "wb") as _f:
        _f.write(b"\0" * 64)
    stt_worker.warm_transcribe(wav, "it", model="small", device="auto")
    stt_worker.warm_transcribe(wav, "it", model="small", device="auto")
    check("D1 the SAME model+device reuses the warm worker (no reload)",
          len(_built) == 1 and _built[0].stopped == 0,
          (len(_built), [w.stopped for w in _built]))
    stt_worker.warm_transcribe(wav, "it", model="small", device="cpu")
    check("D2 a DEVICE change restarts the worker (the new choice applies)",
          len(_built) == 2 and _built[0].stopped == 1,
          (len(_built), [w.stopped for w in _built]))
    stt_worker.warm_transcribe(wav, "it", model="base", device="cpu")
    check("D3 a MODEL change restarts the worker too",
          len(_built) == 3 and _built[1].stopped == 1,
          (len(_built), [w.stopped for w in _built]))
finally:
    stt_worker._get_worker = _real_get
    stt_worker._WORKER = _real_worker

print()
print("a1cec1deb103: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if RESULTS and all(RESULTS) else 1)
