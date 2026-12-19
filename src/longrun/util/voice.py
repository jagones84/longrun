"""Voice: whisper.cpp / openai-whisper STT + sherpa-onnx TTS.

Both backends are optional and auto-detected; nothing here runs unless the
/api/voice routes are hit. Extracted from ``server.py`` (JAG-373).
"""
import os

from longrun.core.events import publish
from longrun.util import paths
from longrun.util.paths import REPO_ROOT as REPO

DATA_DIR = paths.DATA_DIR

WHISPER_BIN = os.environ.get("LONGRUN_WHISPER_BIN") or "whisper-cli"
WHISPER_MODEL = os.environ.get("LONGRUN_WHISPER_MODEL", "")


def resolve_bin():
    """The whisper CLI actually INSTALLED, not the name we hoped for.

    2026-12-04: the default was the literal `whisper-cli`, so a machine with
    openai-whisper installed as `whisper` reported STT as UNAVAILABLE and voice input
    silently did nothing. Try the configured name, then both known spellings.
    """
    import shutil
    for cand in (WHISPER_BIN, "whisper", "whisper-cli", "main"):
        if not cand:
            continue
        found = shutil.which(cand)
        if found:
            return found
        if os.path.isfile(cand):
            return cand
    return WHISPER_BIN


def cuda_available():
    """True when a CUDA device can actually run whisper here.

    2026-12-09 (measured): the warm worker already resolves `device=auto` to CUDA on
    this box (torch 2.14.1+cu130, `torch.cuda.is_available() == True`) and answers in
    0.10-0.18 s/utterance, so a much larger model is affordable. The probe is done on
    the WHISPER venv's interpreter when available (that is the one that matters) and
    degrades to a `torch` import in-process otherwise. Never raises: no torch, no GPU
    or a broken driver all answer False, which only costs accuracy, never voice.
    """
    try:
        import torch  # type: ignore
        return bool(torch.cuda.is_available())
    except Exception:  # noqa: BLE001 — no torch/GPU here; the whisper-venv probe below decides
        pass
    py = _whisper_python()
    if not py:
        return False
    import subprocess as sp
    try:
        r = sp.run([py, "-c", "import torch;print(int(torch.cuda.is_available()))"],
                   capture_output=True, text=True, timeout=60)
        return r.stdout.strip() == "1"
    except Exception:
        return False


def _whisper_python():
    """The interpreter that owns the whisper package, or '' — the same resolution
    `stt_worker._venv_python` uses, kept here so the model CHOICE and the model LOAD
    agree on which interpreter is being asked about the GPU."""
    try:
        from longrun.util import stt_worker
        return stt_worker.whisper_python()
    except Exception:
        return ""


# 2026-12-09: THE default model, ONE owner for the whole voice path.
# MEASURED: the cache holds small.pt (483617219 B, ~244M) AND large-v3-turbo.pt
# (1617941637 B, ~809M); the GPU answers in 0.10-0.18 s/utterance, so the old
# "smallest useful first" choice bought latency nobody needed and paid for it in
# accuracy — the operator's own report ("whisper cannot understand me"). `small`
# stays the fallback for a CPU-only machine, where the bigger model would be slow.
STT_CFG_PATH = os.path.join(REPO, "config", "voice.yaml")
# Settings ▸ Models writes through a SPARSE overlay (the house pattern: hooks, decisions,
# rerank, trace), so the shipped file keeps its comments and a save never drops a key.
STT_OVERLAY_PATH = os.path.join(DATA_DIR, "voice.overlay.yaml")

_STT_CACHE = {"sig": None, "cfg": None}


def _stt_read_yaml(path):
    try:
        from longrun.util import dataio
        with open(path, encoding="utf-8") as f:
            return dataio.load_yaml(f.read()) or {}
    except Exception:  # noqa: BLE001 — an unreadable file means "no value"
        return {}


def stt_config(reload=False):
    """The transcription model/device the operator chose (config/voice.yaml <- overlay).

    mtime-cached, so a Settings save is live on the NEXT transcription with no
    restart. Empty `model` = the hardware default (`default_model_name()`).
    """
    sig = []
    for p in (STT_CFG_PATH, STT_OVERLAY_PATH):
        try:
            st = os.stat(p)
            sig.append((st.st_mtime_ns, st.st_size))
        except OSError:
            sig.append(None)
    sig = tuple(sig)
    if not reload and _STT_CACHE["cfg"] is not None and _STT_CACHE["sig"] == sig:
        return dict(_STT_CACHE["cfg"])
    merged = {}
    for p, s in ((STT_CFG_PATH, sig[0]), (STT_OVERLAY_PATH, sig[1])):
        if s is None:
            continue
        doc = _stt_read_yaml(p)
        if isinstance(doc, dict):
            merged.update(doc)
    model = str(merged.get("model") or "").strip()
    device = str(merged.get("device") or "auto").strip().lower()
    if device not in ("auto", "cuda", "cpu"):
        device = "auto"
    # `reply_voice` is the piper pack id that SPEAKS replies (empty = pick by the reply's
    # language). It lives in the same file and the same mtime cache, so one Settings save
    # is live on the next reply with no restart.
    # 2026-12-19 (operator: "use coqui"): the reply ENGINE is config too — `tts_engine`
    # (auto | xtts | piper) plus the Coqui XTTS keys (`xtts_python` the interpreter that
    # owns the package, `xtts_speaker` a built-in voice, `xtts_ref_wav` a clip to clone).
    # All in the SAME file and the SAME mtime cache, so one Settings save is live.
    engine = str(merged.get("tts_engine") or "auto").strip().lower()
    if engine not in ("auto", "xtts", "piper"):
        engine = "auto"
    out = {"model": model, "device": device,
           "reply_voice": str(merged.get("reply_voice") or "").strip(),
           "tts_engine": engine,
           "xtts_speaker": str(merged.get("xtts_speaker") or "").strip(),
           "xtts_ref_wav": str(merged.get("xtts_ref_wav") or "").strip(),
           "xtts_python": str(merged.get("xtts_python") or "").strip()}
    _STT_CACHE.update(sig=sig, cfg=out)
    return dict(out)


def configured_model_name():
    """The operator's chosen whisper model name, or '' when they left it on auto."""
    return stt_config().get("model") or ""


def reply_voice():
    """The piper pack id the operator chose to SPEAK replies, or '' for auto.

    ONE key (`config/voice.yaml` <- sparse overlay) so the Settings picker and the
    synthesis path cannot disagree; '' keeps the language-based pick in `tts_voices`.
    """
    return stt_config().get("reply_voice") or ""


def xtts_python():
    """The interpreter that owns the Coqui `TTS` package, or '' — ONE resolver.

    2026-12-19: unlike whisper there is no XTTS CLI on PATH, so the interpreter cannot
    be derived from a binary shebang. It comes from `LONGRUN_XTTS_PY` (the machine /
    service EnvironmentFile) first, then the `xtts_python` config key (Settings ▸
    Models ▸ Voice). Never a machine path baked into the code, so the repo stays
    clonable; empty means "no Coqui here" and the piper pack keeps speaking.
    """
    env = os.environ.get("LONGRUN_XTTS_PY", "").strip()
    if env:
        return env
    return stt_config().get("xtts_python") or ""


def tts_engine():
    """The configured reply engine: 'auto' | 'xtts' | 'piper' (`auto` by default)."""
    return stt_config().get("tts_engine") or "auto"


def _reply_engine():
    """'xtts' or 'piper' — the ONE rule that decides which engine SPEAKS a reply.

    `tts_engine` is explicit: `piper` forces the sherpa pack, `xtts` forces Coqui.
    `auto` (default) prefers the higher-quality XTTS when it is onboarded, but an
    EXPLICIT `reply_voice` pack wins — a pack the operator named is a choice, not a
    default to be overridden.
    """
    eng = (stt_config().get("tts_engine") or "auto").strip().lower()
    if eng in ("piper", "xtts"):
        return eng
    if reply_voice():
        return "piper"
    try:
        from longrun.util import tts_worker
        return "xtts" if tts_worker.available() else "piper"
    except Exception:  # noqa: BLE001 — no worker module means the piper pack, never no voice
        return "piper"


def _synth_xtts(text, cfg):
    """Speak with the warm Coqui XTTS worker. Returns the `tts_voices` shape.

    Never raises: an absent/interpreterless worker is `{ok: False, error}` so the
    caller falls back to the piper pack rather than losing the reply.
    """
    try:
        from longrun.util import tts_worker
        r = tts_worker.synthesise(text, "", cfg.get("xtts_speaker") or "",
                                  cfg.get("xtts_ref_wav") or "", DATA_DIR)
    except Exception as e:  # noqa: BLE001 — an XTTS failure falls back; it must not break the reply
        return {"ok": False, "error": str(e)[:200]}
    if r.get("wav"):
        ref = cfg.get("xtts_ref_wav") or ""
        return {"ok": True, "file": r.get("file"), "path": r["wav"],
                "seconds": r.get("seconds"),
                "voice": ("clone:" + os.path.basename(ref)) if ref else "xtts",
                "engine": "xtts"}
    return {"ok": False, "error": r.get("error") or "xtts failed"}


def voice_reply(text, voice_id=""):
    """Speak a REPLY. `voice_id` (an explicit piper pack) wins over the engine choice.

    Returns the catalogue shape {ok, file, path, seconds, voice} — the
    `/api/voice/replies/say` contract — so the chat player keeps working whichever
    engine actually spoke. Falls back to the piper pack when a configured XTTS worker
    is down (a machine without the Coqui venv is EXPECTED, not a fault).
    """
    if not text or not str(text).strip():
        return {"ok": False, "error": "nothing to speak"}
    vid = str(voice_id or "").strip()
    if not vid and _reply_engine() == "xtts":
        r = _synth_xtts(text, stt_config())
        if r.get("ok"):
            publish("voice.tts", chars=len(text), path=r.get("file"), engine="xtts")
            return r
        publish("voice.tts.fallback", reason=str(r.get("error"))[:200])
    from longrun.util import tts_voices
    r = tts_voices.synthesise(text, vid or reply_voice(), DATA_DIR)
    if r.get("ok"):
        publish("voice.tts", chars=len(text), path=r.get("file"), engine="piper")
    return r


def whisper_models():
    """The whisper weights installed in the cache, largest-first, each with its size.

    ONE inventory for the Settings picker AND the status: a model the machine does
    not have must not be offered (it would error on the first transcription).
    """
    cache = os.path.expanduser(os.environ.get("WHISPER_CACHE", "~/.cache/whisper"))
    out = []
    try:
        for fn in os.listdir(cache):
            if not fn.endswith(".pt"):
                continue
            path = os.path.join(cache, fn)
            if not os.path.isfile(path):
                continue
            try:
                size = os.path.getsize(path)
            except OSError:
                size = 0
            out.append({"name": fn[:-3], "path": path, "bytes": size})
    except OSError:
        return []
    out.sort(key=lambda m: (-m["bytes"], m["name"]))
    return out


def _model_file(name):
    """The .pt file a model NAME (or an absolute path) means, or '' when absent."""
    name = str(name or "").strip()
    if not name:
        return ""
    if os.path.isfile(name):
        return name
    cache = os.path.expanduser(os.environ.get("WHISPER_CACHE", "~/.cache/whisper"))
    cand = os.path.join(cache, name if name.endswith(".pt") else name + ".pt")
    return cand if os.path.isfile(cand) else ""


_GPU_MODEL = "large-v3-turbo"
_CPU_MODEL = "small"


def default_model_name(cuda=None):
    """The default whisper model NAME, chosen by hardware. ONE source of truth.

    2026-12-09: this used to exist TWICE — here as an ordered cache list whose first
    hit was `small.pt`, and again in `stt_worker.py` as `a.model or "small"`. Two
    copies of one default drift silently. `stt_worker` now READS this function.
    """
    if cuda is None:
        cuda = cuda_available()
    return _GPU_MODEL if cuda else _CPU_MODEL


def resolve_model():
    """The whisper weights to use, or '' when there is nothing to run.

    2026-12-04: an empty LONGRUN_WHISPER_MODEL made `voice_stt` answer "model not
    configured" even though the machine had six models on disk. Fall back to the
    standard openai-whisper cache.
    2026-12-09: the fallback is no longer "smallest useful first" — it is
    `default_model_name()`, the ONE owner: `large-v3-turbo` on CUDA, `small` on CPU.
    An explicit LONGRUN_WHISPER_MODEL still wins outright.
    """
    if WHISPER_MODEL:
        return _whisper_model_arg()
    # Settings ▸ Models ▸ Transcription: the operator's pick wins over the hardware
    # default (an explicit env var still wins over everything, as before).
    chosen = configured_model_name()
    if chosen:
        got = _model_file(chosen)
        if got:
            return got
        # A chosen model whose weights are NOT on disk must not silently fall back to a
        # different one: the operator asked for it, so report it as unavailable.
        return ""
    cache = os.path.expanduser(os.environ.get("WHISPER_CACHE", "~/.cache/whisper"))
    preferred = default_model_name()
    # The preferred model first, then the rest of the cache as a graceful ladder, so a
    # machine missing the big weights still has voice instead of "model not configured".
    order = [preferred + ".pt"] + [n + ".pt" for n in
             ("large-v3-turbo", "medium", "small", "base", "tiny", "large-v3")
             if n != preferred]
    for name in order:
        cand = os.path.join(cache, name)
        if os.path.isfile(cand):
            return cand
    return ""
SHERPA_TTS_MODEL = os.environ.get("LONGRUN_SHERPA_TTS_MODEL", "")


def _whisper_model_arg():
    """Model argument for the STT CLI: a real file path when configured as one,
    otherwise the bare name (openai-whisper resolves names from its cache)."""
    if WHISPER_MODEL and os.path.isfile(WHISPER_MODEL):
        return WHISPER_MODEL
    return WHISPER_MODEL


_whisper_style_cache = {}


def _whisper_style(bin_path):
    """'openai' if the CLI speaks openai-whisper flags (--output_format), else
    'cpp' for whisper.cpp-style CLIs (-m/-nt/-f). Detected once per process."""
    if bin_path in _whisper_style_cache:
        return _whisper_style_cache[bin_path]
    style = "cpp"
    import subprocess as sp
    try:
        out = sp.run([bin_path, "--help"], capture_output=True, text=True, timeout=15)
        blob = (out.stdout or "") + (out.stderr or "")
        style = "openai" if "output_format" in blob else "cpp"
    except Exception:  # noqa: BLE001 — probe failure keeps the cpp default already set
        pass
    _whisper_style_cache[bin_path] = style
    return style


def _tts_status():
    """The TTS half of the status, from the ONE catalogue that discovers the packs.

    2026-12-09 (measured): this used to read ONLY `LONGRUN_SHERPA_TTS_MODEL`, so a
    machine with two installed Piper packs reported `available: false, model: ""`
    while `tts_voices.list_voices()` answered `enabled: true` with both of them. Two
    sources of truth for one question — and the UI greyed out a voice that worked.
    The catalogue owns discovery; this only RESHAPES it for the status contract.
    """
    try:
        from longrun.util import tts_voices
        cat = tts_voices.list_voices()
    except Exception:  # noqa: BLE001 — a broken catalogue must not break the status
        cat = {}
    voices = cat.get("voices") or []
    # 2026-12-19: WHICH engine SPEAKS is a POLICY owned here (`_reply_engine`), NOT a fact
    # the discovery catalogue can answer. The old code read the catalogue's `engine` key,
    # which named the piper pack family — so the status said `sherpa-onnx` while `voice_reply`
    # was answering from Coqui XTTS. One owner, so the status and `/say` cannot disagree.
    backend = _reply_engine()
    return {"backend": backend,
            "model": (voices[0]["id"] if voices else ""),
            "voices": [v["id"] for v in voices],
            "xtts": bool(cat.get("xtts")),
            "available": bool(cat.get("enabled"))}


def voice_status():
    """Detect whisper.cpp / openai-whisper and sherpa-onnx availability (evidence-based)."""
    import shutil
    bin_path = resolve_bin()
    model = resolve_model()
    bin_found = bool(shutil.which(bin_path) or os.path.isfile(bin_path))
    cfg = stt_config()
    stt = {"backend": "whisper", "bin": bin_path,
           "style": _whisper_style(bin_path) if bin_found else None,
           "model": model,
           "chosen": cfg.get("model") or "",
           "device": cfg.get("device") or "auto",
           "available": bin_found and bool(model)}
    return {"stt": stt, "tts": _tts_status()}


# 2026-12-09: the language an Italian operator gets when NOTHING says otherwise.
# MEASURED: openai-whisper with no language on a ~2 s clip auto-detects and usually
# answers ENGLISH, so an Italian sentence came back as English-looking gibberish —
# the operator's "non capisce, ne italiano ne inglese". Detection is still available,
# but only when the UI literally asks for it (`auto`).
_DEFAULT_LANG = "it"


def _detect_lang():
    """The operator's STANDING language choice (LONGRUN_STT_LANG), or ''.

    2026-12-05: pinned HERE rather than left to whisper's own auto-detect, which on a
    short utterance defaults to English and returns English-ish text for Italian
    speech. Kept as the env reader; `resolve_language` is the ONE rule that decides.
    """
    return os.environ.get("LONGRUN_STT_LANG", "").strip()


def resolve_language(ui_value=None, env=None):
    """The ONE language rule for the whole voice path. Never guesses by omission.

    Precedence, highest first:
      1. an EXPLICIT code from the UI (`it`, `en`, …) — the operator said so;
      2. the UI literal `auto` — detection, but only because it was ASKED for;
      3. LONGRUN_STT_LANG — the operator's standing choice;
      4. the pinned default (`it`).

    2026-12-09 (operator: "whisper non capisce, ne italiano ne inglese"). The old rule
    collapsed (3) and (4) into "" — i.e. DETECT — so a short Italian phrase was handed
    to whisper with no language and came back English. An omitted language is not a
    request to detect; it is a request for the operator's language.
    """
    v = (ui_value or "").strip()
    if v and v.lower() != "auto":
        return v.lower()
    if v.lower() == "auto":
        return ""          # explicit opt-in to detection
    env = os.environ if env is None else env
    return (env.get("LONGRUN_STT_LANG", "") or "").strip() or _DEFAULT_LANG


# 2026-12-18 (measured on this machine): a microphone capture of PURE SILENCE came
# back from whisper as the text 'Grazie a tutti.' and was written into the operator's
# message box — a message the operator never said. Whisper's own metrics do NOT
# separate silence from speech (no_speech_prob 0.0 on silence AND on speech;
# avg_logprob -0.218 silence / -0.299 tone / -0.126 real speech; compression_ratio
# 0.652), so no confidence/logprob filter can catch it. Audio ENERGY does:
#     pure silence              RMS 0.000   peak 0.000
#     220 Hz tone (amp 0.05)    RMS 0.035   peak 0.050
#     real synthesised speech   RMS 0.131   peak 0.559
# The gate sits at 0.005 RMS (normalised to full scale): ~7x below the quietest real
# signal measured (0.035) and far above digital silence (0.000), so only effectively
# empty clips are refused. FAIL-OPEN: anything unreadable as a PCM wav (not a wav,
# missing, odd sample width, empty) falls through to whisper unchanged — existing
# callers deliberately hand voice_stt non-wav paths.
_SILENCE_RMS_GATE = 0.005


def _wav_is_silent(path, threshold=_SILENCE_RMS_GATE):
    """True when the wav's RMS (normalised to full scale) is below `threshold`.

    False — do NOT gate — when the file cannot be read as a PCM wav at all: the
    gate may only refuse clips it has actually measured. stdlib only (wave+struct).
    """
    import struct
    import wave
    try:
        with wave.open(path, "rb") as w:
            width = w.getsampwidth()
            if width not in (1, 2, 3, 4):
                return False          # unusual layout: fail open
            frames = w.readframes(w.getnframes())
            size = width
            count = len(frames) // size
            if count <= 0:
                return True           # a wav with NO frames is the most silent clip there is
            if width == 3:
                # 24-bit PCM: no struct format, unpack by hand
                samples = [int.from_bytes(frames[i * 3:i * 3 + 3], "little", signed=True)
                           for i in range(count)]
            else:
                fmt = {1: "B", 2: "h", 4: "i"}[width]
                samples = struct.unpack("<%d%s" % (count, fmt), frames[:count * size])
    except Exception:  # noqa: BLE001 — not a wav / missing / truncated: do NOT gate
        return False
    acc = 0.0
    # Every 8th sample is plenty to answer "is there any energy here" and keeps a
    # 60 s 48 kHz clip off a multi-million-iteration Python loop.
    step = max(1, len(samples) // 8000)
    used = samples[::step]
    for s in used:
        v = float(s)
        if width == 1:
            v -= 128.0                # 8-bit wav is unsigned; silence sits at 128
        acc += v * v
    rms = (acc / len(used)) ** 0.5
    full = float(1 << (8 * width - 1))
    return (rms / full) < threshold


def voice_stt(wav_path, language=""):
    """Transcribe a wav with the configured whisper CLI (openai-whisper or
    whisper.cpp style, auto-detected). Returns {text} or {error}.

    2026-12-05 (operator): "se parlo inglese usa l'inglese, se parlo italiano
    l'italiano". whisper must be TOLD a language on short utterances: with no
    `--language` it auto-detects and, on a 2-second phrase, usually falls back to
    English. So the caller may pass an explicit code, and when it does not, the
    language is detected here and passed explicitly anyway.
    """
    if not wav_path or not os.path.isfile(wav_path):
        return {"error": "wav path required"}
    # 2026-12-18: the silence gate. A clip with no measurable energy must never
    # reach whisper — on this machine whisper answered pure silence with the text
    # 'Grazie a tutti.', which was then SENT as an operator message. Measured
    # numbers and the threshold rationale live on `_SILENCE_RMS_GATE` above;
    # unreadable/non-wav input fails OPEN here and reaches whisper as before.
    if _wav_is_silent(wav_path):
        return {"text": ""}
    # 2026-12-09: ONE rule decides the language (`resolve_language`). The UI's `auto`
    # still means "detect", but an OMITTED language now pins the operator's language
    # instead of silently asking whisper to detect — which on a 2 s Italian clip
    # answered English.
    lang = resolve_language(language)
    bin_path = resolve_bin()
    model = resolve_model()
    if not model:
        chosen = configured_model_name()
        if chosen:
            return {"error": "the chosen transcription model %r has no weights on disk "
                             "(set Settings ▸ Models ▸ Transcription to an installed model, "
                             "or download %s.pt into WHISPER_CACHE)" % (chosen, chosen)}
        return {"error": "whisper model not configured (LONGRUN_WHISPER_MODEL) and none found in the cache"}

    # 2026-12-05 (operator): the wait was too long. MEASURED: the CLI reloads the
    # weights on EVERY call, so a 2 s phrase cost 4.6 s and an 8 s phrase cost the
    # same -- the cost was the LOAD, not the audio. A warm worker answers in
    # ~0.1-0.2 s on this GPU. It is tried FIRST; the CLI below stays as the fallback
    # so a missing venv, a dead child or a broken GPU degrades to 'slow but working'
    # and never to 'voice is broken'. LONGRUN_STT_WARM=0 disables it outright.
    if os.environ.get("LONGRUN_STT_WARM", "1") not in ("0", "false", "False"):
        try:
            from longrun.util import stt_worker
            warm = stt_worker.warm_transcribe(wav_path, lang, model=model,
                                               device=stt_config().get("device") or "auto")
            if "text" in warm:
                publish("voice.stt", chars=len(warm.get("text") or ""), warm=True)
                return {"text": warm["text"]}
            # An error here is EXPECTED on a machine without the venv: fall through to
            # the CLI rather than failing the operator's sentence.
            publish("voice.stt.fallback", reason=str(warm.get("error"))[:200])
        except Exception as e:
            publish("voice.stt.fallback", reason=str(e)[:200])

    import subprocess as sp
    import tempfile
    try:
        if _whisper_style(bin_path) == "openai":
            with tempfile.TemporaryDirectory() as outdir:
                cmd = [bin_path, "--model", model,
                       "--output_format", "txt", "--output_dir", outdir, wav_path]
                if lang:
                    cmd[1:1] = ["--language", lang]
                out = sp.run(cmd, capture_output=True, text=True, timeout=300)
                stem = os.path.splitext(os.path.basename(wav_path))[0] + ".txt"
                txt = os.path.join(outdir, stem)
                if os.path.isfile(txt):
                    with open(txt, encoding="utf-8") as _f:
                        text = _f.read().strip()
                else:
                    text = (out.stdout or "").strip()
        else:
            cmd = [bin_path, "-m", resolve_model(), "-nt"]
            if lang:
                cmd += ["-l", lang]
            cmd += ["-f", wav_path]
            out = sp.run(cmd, capture_output=True, text=True, timeout=120)
            text = out.stdout.strip()
        publish("voice.stt", chars=len(text))
        return {"text": text}
    except Exception as e:
        return {"error": str(e)}


def voice_tts(text):
    """Synthesize speech to a wav in data/. Returns {path, file, seconds} or {error}.

    2026-12-19 (operator: "use coqui"): this ONE synthesis seam now chooses the ENGINE
    too — Coqui XTTS v2 (very high quality, Italian + English, voice cloning) when it
    is onboarded, the sherpa-onnx piper pack otherwise. `voice_reply` owns that rule,
    so the Settings picker, the chat player and this route cannot disagree.

    2026-12-09: this used to gate on `LONGRUN_SHERPA_TTS_MODEL` and build its OWN
    sherpa config, so a machine with packs discovered on disk but no env var answered
    "TTS model not configured" while the catalogue offered both voices — the same two
    sources of truth as the status. The catalogue owns discovery AND synthesis; this
    keeps only the {path, file, seconds} contract the routes and the CLI speak.
    """
    if not text.strip():
        return {"error": "text required"}
    r = voice_reply(text)
    if not r.get("ok"):
        return {"error": r.get("error") or "TTS failed"}
    return {"path": r["path"], "file": r["file"], "seconds": r["seconds"]}

