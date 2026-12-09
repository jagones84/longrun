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


def resolve_model():
    """The whisper weights to use, or '' when there is nothing to run.

    2026-12-04: an empty LONGRUN_WHISPER_MODEL made `voice_stt` answer "model not
    configured" even though the machine had six models on disk. Fall back to the
    standard openai-whisper cache, smallest useful first, so voice works out of the
    box and `small` keeps the stop-to-text latency sane.
    """
    if WHISPER_MODEL:
        return _whisper_model_arg()
    cache = os.path.expanduser(os.environ.get("WHISPER_CACHE", "~/.cache/whisper"))
    for name in ("small.pt", "base.pt", "medium.pt", "tiny.pt", "large-v3-turbo.pt",
                 "large-v3.pt"):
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
    except Exception:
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
        return {"backend": "sherpa-onnx", "model": "", "voices": [], "available": False}
    voices = cat.get("voices") or []
    return {"backend": "sherpa-onnx",
            "model": (voices[0]["id"] if voices else ""),
            "voices": [v["id"] for v in voices],
            "available": bool(cat.get("enabled"))}


def voice_status():
    """Detect whisper.cpp / openai-whisper and sherpa-onnx availability (evidence-based)."""
    import shutil
    bin_path = resolve_bin()
    model = resolve_model()
    bin_found = bool(shutil.which(bin_path) or os.path.isfile(bin_path))
    stt = {"backend": "whisper", "bin": bin_path,
           "style": _whisper_style(bin_path) if bin_found else None,
           "model": model,
           "available": bin_found and bool(model)}
    return {"stt": stt, "tts": _tts_status()}


def _detect_lang():
    """The language to hand whisper when the caller does not say.

    2026-12-05: pinned HERE rather than left to whisper's own auto-detect, which on a
    short utterance defaults to English and returns English-ish text for Italian
    speech. LONGRUN_STT_LANG is the operator's standing choice; without it we return
    "" and whisper auto-detects, which is right on long audio.
    """
    return os.environ.get("LONGRUN_STT_LANG", "").strip()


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
    # 2026-12-09: the UI's language control sends the literal `auto` when it wants
    # detection. Treat it as "no language" so whisper detects, instead of handing the
    # engine a word it cannot resolve.
    lang = (language or "").strip()
    if lang.lower() == "auto":
        lang = ""
    lang = lang or _detect_lang()
    bin_path = resolve_bin()
    model = resolve_model()
    if not model:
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
            warm = stt_worker.warm_transcribe(wav_path, lang, model=model)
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
    """Synthesize speech with sherpa-onnx (VITS/piper) to a wav in data/.
    Returns {path, file, seconds} or {error}.

    2026-12-09: this used to gate on `LONGRUN_SHERPA_TTS_MODEL` and build its OWN
    sherpa config, so a machine with packs discovered on disk but no env var answered
    "TTS model not configured" while the catalogue offered both voices — the same two
    sources of truth as the status. The catalogue owns discovery AND synthesis; this
    keeps only the {path, file, seconds} contract the routes and the CLI speak.
    """
    if not text.strip():
        return {"error": "text required"}
    from longrun.util import tts_voices
    r = tts_voices.synthesise(text, "", DATA_DIR)
    if not r.get("ok"):
        return {"error": r.get("error") or "TTS failed"}
    publish("voice.tts", chars=len(text), path=r.get("file"))
    return {"path": r["path"], "file": r["file"], "seconds": r["seconds"]}

