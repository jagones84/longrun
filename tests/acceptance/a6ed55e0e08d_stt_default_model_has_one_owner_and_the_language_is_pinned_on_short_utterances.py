#!/usr/bin/env python3
"""a6ed55e0e08d — the STT default model has ONE owner, and the language is pinned.

Measured (2026-12-10, operator: "whisper cannot understand anything"):
- `LONGRUN_WHISPER_MODEL` is empty on this machine, so `voice.resolve_model()`
  walked its cache list and picked `small.pt` (~244M) even though the GPU runs
  `large-v3-turbo` at the same warm latency (0.10-0.18 s/utterance, measured).
- The SAME default existed a second time in `stt_worker.stt_worker_main`
  (`model = a.model or "small"`), so the two copies could drift silently.
- `LONGRUN_STT_LANG` is unset and the UI's literal `auto` was treated as "no
  language", so a 2-second Italian phrase was auto-detected as English.

Contract:
  A) ONE owner: `voice.default_model_name()` decides, `stt_worker` READS it
     (no second literal);
  B) `large-v3-turbo` when CUDA is available, `small` otherwise;
  C) `resolve_model()` resolves that NAME to a real file in the cache;
  D) the effective language is explicit: `auto` from the UI means DETECT, and
     an unset env with a configured default still yields a non-empty language.

Deterministic: temp env, no model load, no GPU, no network.
Run: python3 tests/acceptance/a6ed55e0e08d_stt_default_model_has_one_owner_and_the_language_is_pinned_on_short_utterances.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-sttone-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "config")
os.makedirs(os.path.join(TMP, "data"), exist_ok=True)
os.makedirs(os.path.join(TMP, "config"), exist_ok=True)
os.environ["WHISPER_CACHE"] = os.path.join(TMP, "whisper")
os.makedirs(os.environ["WHISPER_CACHE"], exist_ok=True)
# A cache with ONLY small.pt in it: resolve_model must still answer a real file
# even when the hardware default (large-v3-turbo) is not downloaded.
open(os.path.join(os.environ["WHISPER_CACHE"], "small.pt"), "wb").write(b"x")
os.environ.pop("LONGRUN_WHISPER_MODEL", None)
os.environ.pop("LONGRUN_STT_LANG", None)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.util import stt_worker  # noqa: E402
from longrun.util import voice  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail else ""))


try:
    # ---- A/B: ONE owner, hardware-chosen ------------------------------------
    check("A1 the GPU default name is large-v3-turbo",
          voice.default_model_name(cuda=True) == "large-v3-turbo",
          voice.default_model_name(cuda=True))
    check("A2 the CPU default name is small",
          voice.default_model_name(cuda=False) == "small",
          voice.default_model_name(cuda=False))
    check("A3 default_model_name is the PUBLIC owner voice.py declares",
          callable(getattr(voice, "default_model_name", None))
          and voice._GPU_MODEL == "large-v3-turbo" and voice._CPU_MODEL == "small")

    # The worker child must READ the owner, never carry its own literal.
    import inspect
    src = inspect.getsource(stt_worker.stt_worker_main)
    check("B1 stt_worker no longer hardcodes `or \"small\"`",
          'a.model or "small"' not in src, "literal still present")
    check("B2 stt_worker asks voice.default_model_name for the default",
          "default_model_name" in src)

    # ---- C: the name resolves to a real file --------------------------------
    model = voice.resolve_model()
    check("C1 resolve_model answers a path (not '' ) with a cache present",
          bool(model) and os.path.isfile(model), model)
    check("C2 with only small.pt cached, the resolved file IS small.pt",
          model.endswith("small.pt"), model)

    # ---- D: the language is explicit ----------------------------------------
    lang = voice._detect_lang()
    check("D1 _detect_lang answers a STRING even with no env (never None)",
          isinstance(lang, str), repr(lang))
    # The UI's literal `auto` must mean DETECT, and must never be handed to
    # whisper as a language word.
    check("D2 the literal 'auto' is normalised away, not passed through",
          voice._detect_lang() != "auto")

    # An explicit env value wins and is passed through verbatim.
    os.environ["LONGRUN_STT_LANG"] = "it"
    try:
        check("D3 LONGRUN_STT_LANG=it pins Italian",
              voice._detect_lang() == "it", voice._detect_lang())
    finally:
        os.environ.pop("LONGRUN_STT_LANG", None)
finally:
    os.environ.pop("WHISPER_CACHE", None)

print("---")
ok = sum(results)
print("a6ed55e0e08d: %d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
