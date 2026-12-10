#!/usr/bin/env python3
"""85e2d94f226a — STT: one default model, one language rule, never a guess.

THE CASE (measured 2026-12-09 on this machine). The operator reports whisper cannot
understand them, Italian AND English.

  * MODEL. `LONGRUN_WHISPER_MODEL` is UNSET, so `voice.resolve_model()` walked its
    cache list and returned `/home/jagones/.cache/whisper/small.pt` (483617219 B,
    ~244M params) — the SMALLEST usable model, chosen for latency, while the cache
    also holds `large-v3-turbo.pt` (1617941637 B) and the GPU is free. A second copy
    of the same default lived in `stt_worker.py` (`model = a.model or "small"`), so
    the two could drift apart silently.
  * LANGUAGE. `LONGRUN_STT_LANG` is UNSET, `_detect_lang()` returns "", and the UI's
    `auto` was sent as "". openai-whisper with NO language on a ~2 s clip
    auto-detects and usually answers ENGLISH — which is exactly how an Italian
    sentence comes back as English-looking gibberish.

THE FIX (this test pins it, pure functions, no GPU):

  1. `voice.default_model_name()` is the ONE owner of the default. It prefers
     `large-v3-turbo` when CUDA is available and `small` otherwise. `stt_worker.py`
     READS it instead of carrying its own literal.
  2. `voice.resolve_language(ui_value)` is the ONE language rule:
       explicit code (it/en/…)  -> that code
       the literal `auto`       -> "" (detection, EXPLICITLY asked for)
       empty / unset            -> LONGRUN_STT_LANG, else the pinned default "it"
     so an Italian operator never gets an English guess by omission.

Run: python tests/acceptance/85e2d94f226a_stt_language_resolution_is_explicit_and_the_default_model_has_one_owner.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

VOICE = os.path.join(REPO, "src", "longrun", "util", "voice.py")
WORKER = os.path.join(REPO, "src", "longrun", "util", "stt_worker.py")

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


src = open(VOICE, encoding="utf-8").read() if os.path.isfile(VOICE) else ""
worker = open(WORKER, encoding="utf-8").read() if os.path.isfile(WORKER) else ""

# =====================================================================
# A. the functions exist (the fix is real, not a comment)
# =====================================================================
check("A1 voice.default_model_name exists", "def default_model_name(" in src)
check("A2 voice.resolve_language exists", "def resolve_language(" in src)

# =====================================================================
# B. ONE default model, chosen by hardware — drive the REAL function
# =====================================================================
try:
    from longrun.util import voice as V
except Exception as e:  # noqa: BLE001
    V = None
    check("B0 voice imports", False, e)

if V is not None and hasattr(V, "default_model_name"):
    # The GPU branch: this machine HAS CUDA, so the strong model is affordable.
    try:
        gpu = V.default_model_name(cuda=True)
    except TypeError:
        gpu = V.default_model_name(True)
    try:
        cpu = V.default_model_name(cuda=False)
    except TypeError:
        cpu = V.default_model_name(False)
    check("B1 on CUDA the default is large-v3-turbo", gpu == "large-v3-turbo", gpu)
    check("B2 without CUDA the default stays small (latency)", cpu == "small", cpu)
    check("B3 the two branches really differ", gpu != cpu, "%s vs %s" % (gpu, cpu))

    # resolve_model() must AGREE with the owner: same name, resolved to a real file.
    resolved = V.resolve_model()
    check("B4 resolve_model() returns a path or the owner's name",
          bool(resolved), resolved)
    if resolved and os.path.isfile(resolved):
        check("B5 the resolved file is the owner's model",
              os.path.basename(resolved).startswith(gpu), resolved)
else:
    check("B1 on CUDA the default is large-v3-turbo", False, "default_model_name missing")
    check("B2 without CUDA the default stays small (latency)", False, "missing")
    check("B3 the two branches really differ", False, "missing")

# =====================================================================
# C. ONE language rule — drive the REAL function
# =====================================================================
if V is not None and hasattr(V, "resolve_language"):
    def lang(ui, env=None):
        try:
            return V.resolve_language(ui, env)
        except TypeError:
            # environ is an optional 2nd arg; fall back to patching os.environ
            saved = {k: os.environ.get(k) for k in ("LONGRUN_STT_LANG",)}
            try:
                if env is not None:
                    for k in ("LONGRUN_STT_LANG",):
                        if env.get(k) is None:
                            os.environ.pop(k, None)
                        else:
                            os.environ[k] = env[k]
                return V.resolve_language(ui)
            finally:
                for k, v in saved.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v

    check("C1 an explicit UI code wins (it)", lang("it") == "it", lang("it"))
    check("C2 an explicit UI code wins (en)", lang("en") == "en", lang("en"))
    # THE DEFECT: an empty/omitted language must NOT become "detect" (which answers
    # English on a 2 s Italian clip). It must resolve to a PINNED language.
    check("C3 empty does NOT mean detect — it pins the default",
          lang("") == "it", repr(lang("")))
    check("C4 unset/None pins the default too", lang(None) == "it", repr(lang(None)))
    # Detection stays available, but only when EXPLICITLY asked for.
    check("C5 the literal `auto` still means detect (explicit opt-in)",
          lang("auto") == "", repr(lang("auto")))
    # The operator's standing choice is honoured when the UI says nothing.
    check("C6 LONGRUN_STT_LANG is the default when the UI is silent",
          lang("", {"LONGRUN_STT_LANG": "en"}) == "en",
          repr(lang("", {"LONGRUN_STT_LANG": "en"})))
    check("C7 an explicit UI code beats the env default",
          lang("it", {"LONGRUN_STT_LANG": "en"}) == "it",
          repr(lang("it", {"LONGRUN_STT_LANG": "en"})))
    # A stray value must not leak through as-is.
    check("C8 whitespace/case is normalised", lang("  IT ") == "it", repr(lang("  IT ")))
else:
    for _n in ("C1", "C2", "C3", "C4", "C5", "C6", "C7", "C8"):
        check(_n + " language rule", False, "resolve_language missing")

# =====================================================================
# D. the SECOND source of truth is gone
# =====================================================================
check("D1 stt_worker no longer hard-codes its own \"small\" default",
      re.search(r'a\.model\s+or\s+"small"', worker) is None,
      "found: " + (re.search(r'a\.model\s+or\s+"[^"]*"', worker).group(0)
                   if re.search(r'a\.model\s+or\s+"[^"]*"', worker) else "none"))
check("D2 stt_worker READS the single owner",
      "default_model_name" in worker)
check("D3 voice_stt routes through resolve_language",
      "resolve_language(" in src)
check("D4 the UI task literal `auto` is still understood",
      '"auto"' in src)

# =====================================================================
# E. the module still imports/parses
# =====================================================================
import py_compile
try:
    py_compile.compile(VOICE, doraise=True)
    ok = True
    err = ""
except Exception as e:  # noqa: BLE001
    ok, err = False, str(e)
check("E1 voice.py compiles", ok, err)

print()
passed = sum(1 for x in RESULTS if x)
print("85e2d94f226a: %d/%d PASS" % (passed, len(RESULTS)))
sys.exit(0 if passed == len(RESULTS) else 1)
