"""Preset voices for reply-to-speech, with a HARD rule: this module never breaks the app.

2026-12-05 (operator): "non tutti possono permettersi quello come dipendenza ... deve
funzionare anche senza, se ci sono errori non si blocca l'app". So every entry point here
is total: it answers a plain dict and swallows every exception. A missing engine, a bad
voice name, a missing model file, a crashed backend — all of them degrade to
``available: false`` and the chat keeps working exactly as before.

The voice list is NOT hardcoded from a vendor: each PACK is discovered from the files on
disk, and a pack that is absent is simply not offered. Today only the sherpa-onnx
(VITS/piper) pack can actually synthesise; the others are listed so the UI can explain
why they are greyed out instead of silently missing.
"""
import os
import re
import uuid


def _safe(fn, default):
    """Run fn; on ANY exception return default. The whole module goes through this."""
    try:
        return fn()
    except Exception:  # noqa: BLE001 — by design: voice must never raise into the app
        return default


# Where a VITS/piper pack may live. Each entry is a MODEL FILE; the voice's own
# tokens.txt and espeak-ng-data are expected beside it, and a missing sibling is
# tolerated (sherpa-onnx accepts an empty data_dir).
def _search_roots():
    roots = []
    for env in ("LONGRUN_TTS_DIR", "LONGRUN_VOICE_DIR"):
        v = os.environ.get(env)
        if v:
            roots.append(v)
    home = os.path.expanduser("~")
    roots += [
        # where a voice pack already lives on this machine: the harness data home.
        os.path.join(home, ".longrun", "data", "models"),
        os.path.join(home, ".longrun", "models", "tts"),
        os.path.join(home, ".local", "share", "sherpa-onnx"),
        os.path.join(home, "models", "tts"),
    ]
    # A pack named by the existing single-voice setting is honoured too, so an
    # operator who already configured LONGRUN_SHERPA_TTS_MODEL sees it in the list.
    single = os.environ.get("LONGRUN_SHERPA_TTS_MODEL")
    if single:
        roots.append(os.path.dirname(single))
        roots.append(os.path.dirname(os.path.dirname(single)))
    seen, out = set(), []
    for r in roots:
        if r and r not in seen:
            seen.add(r)
            out.append(r)
    return out


# A pack is a directory holding exactly one .onnx voice model. The DIRECTORY NAME is
# the voice id the UI uses; the human label comes from the name itself so a pack
# dropped in by hand needs no registration step.
def discover_packs():
    def _go():
        found = []
        for root in _search_roots():
            if not os.path.isdir(root):
                continue
            for name in sorted(os.listdir(root)):
                d = os.path.join(root, name)
                if not os.path.isdir(d):
                    continue
                onnx = [f for f in os.listdir(d) if f.endswith(".onnx")]
                if not onnx:
                    # The pack may sit one level down (`<name>/<name>.onnx`).
                    for sub in sorted(os.listdir(d)):
                        sd = os.path.join(d, sub)
                        if not os.path.isdir(sd):
                            continue
                        inner = [f for f in os.listdir(sd) if f.endswith(".onnx")]
                        if inner:
                            onnx = [os.path.join(sub, inner[0])]
                            break
                if not onnx:
                    continue
                model = os.path.join(d, onnx[0])
                found.append({
                    "id": name,
                    "label": _prettify(name),
                    "model": model,
                    "root": d,
                    "bytes": os.path.getsize(model),
                })
        return found
    return _safe(_go, [])


# The piper/icefall id carries the engine and family first; drop them so the label
# starts at the locale.
_ENGINE_WORDS = ("vits", "piper", "matcha", "kokoro", "icefall", "melo", "tts")


def _prettify(name):
    """`vits-piper-it_IT-riccardo-x_low` -> `Riccardo (it_IT, x_low)` — the human name.

    2026-12-19 (operator: the voices were indistinguishable): the old parser split on
    EVERY separator, including the `_` inside the locale `it_IT`, so `parts` became
    `[vits, piper, it, IT, riccardo, x, low]` and every installed pack rendered as
    `It (vits, IT)` — no one could tell them apart or see the quality. The convention
    is `<engine>-<family>-<locale>-<speaker>-<quality>`; parse THAT. An id that does
    not match degrades to a plain title-case string, never an error.
    """
    toks = [t for t in str(name).split("-") if t]
    while toks and toks[0].lower() in _ENGINE_WORDS:
        toks.pop(0)
    locale = ""
    if toks and re.match(r"^[a-z]{2}_[A-Za-z]{2,}$", toks[0]):
        locale = toks.pop(0)
    if not toks:
        return str(name).replace("_", " ").replace("-", " ").title()
    speaker = toks.pop(0).replace("_", " ").title()
    quality = " ".join(toks)
    extra = ", ".join(x for x in (locale, quality) if x)
    return "%s (%s)" % (speaker, extra) if extra else speaker


def engine_available():
    """True only when the OPTIONAL python package is importable. No side effects."""
    def _go():
        import sherpa_onnx  # noqa: F401
        return True
    return _safe(_go, False)


def xtts_available():
    """True when a Coqui XTTS interpreter is configured — the OTHER reply engine.

    2026-12-19 (operator: "use coqui"): the reply engine can be Coqui XTTS v2 instead
    of these piper packs, so "can the server speak at all?" is no longer piper-only.
    The interpreter's OWN resolver (`voice.xtts_python`) is the single source; this
    only asks it. Never raises.
    """
    def _go():
        from longrun.util import tts_worker
        return bool(tts_worker.available())
    return _safe(_go, False)


def list_voices():
    """The voice catalogue. Always answers a dict; never raises."""
    def _go():
        packs = discover_packs()
        have_engine = engine_available()
        xtts = xtts_available()
        voices = [{
            "id": p["id"],
            "label": p["label"],
            "engine": "sherpa-onnx",
            "bytes": p["bytes"],
            "usable": bool(have_engine),
        } for p in packs]
        piper_ok = bool(have_engine and voices)
        enabled = piper_ok or xtts
        return {
            "ok": True,
            "enabled": enabled,
            "engine_installed": bool(have_engine or xtts),
            # 2026-12-19: WHICH engine speaks a reply is a POLICY owned by `voice`
            # (`_reply_engine`, from the `tts_engine` key), not a fact this discovery
            # module can answer — its old `engine` key said `sherpa-onnx` while Coqui XTTS
            # was the live voice. It now reports only the packs found, whether Coqui exists,
            # and whether ANY voice can speak. The speaking engine comes from
            # `voice.voice_status()` (`.tts.backend`) and `/api/voice/replies/say`.
            "xtts": xtts,
            "voices": voices,
            "reason": ("" if enabled else
                       ("no sherpa-onnx package" if not have_engine else
                        "no voice pack installed (set LONGRUN_TTS_DIR)")),
        }
    return _safe(_go, {"ok": False, "enabled": False,
                       "engine_installed": False, "xtts": False, "voices": [],
                       "reason": "voice layer unavailable"})


def _pack(voice_id):
    for p in discover_packs():
        if p["id"] == voice_id:
            return p
    return None


def guess_lang(text):
    """A rough language guess — enough to PICK A VOICE, never to translate.

    A Piper voice is monolingual: Italian text read by an English voice comes out with
    English phonetics. With more than one voice installed we must not blindly use the
    first one. This scores function words and accents; a wrong guess costs an accent,
    never a broken reply.
    """
    t = (text or "").lower()
    if not t.strip():
        return ""
    it = sum(t.count(w) for w in (
        " il ", " la ", " che ", " di ", " non ", " per ", " una ", " sono ",
        " questo ", " anche ", " cosa ", " come ", " con ", " mio ", " sei ",
        # words an Italian speaker very often types WITHOUT the accent (e11bef0929fd D1
        # failed on exactly this: no function words and no accents in the sample)
        " perche ", " pero ", " gia ", " cosi ", " piu ", " puo ", " cioe ",
        " citta ", " caffe ", " essere ", " ecco ", " ancora ", " sempre "))
    en = sum(t.count(w) for w in (
        " the ", " and ", " is ", " you ", " that ", " for ", " with ", " this ",
        " have ", " what ", " are ", " of ", " to "))
    if any(c in t for c in "\u00e0\u00e8\u00e9\u00ec\u00f2\u00f9"):
        it += 2
    if it == 0 and en == 0:
        return ""
    return "it" if it >= en else "en"


def voices_for_lang(lang):
    """Installed packs whose id carries that language tag."""
    if not lang:
        return []
    tag = lang.lower()[:2]
    out = []
    for p in discover_packs():
        # A pack id carries the locale as `it_IT` / `en_US`; lowercased that is `it_it`,
        # so matching on ONE separator misses it (found live: Italian text was spoken
        # by the English voice because `-it-` never matched `-it_it-`). Normalise every
        # separator to `-` and look for the tag as a WHOLE segment.
        low = p["id"].lower().replace("_", "-")
        if low.startswith(tag + "-") or ("-" + tag + "-") in low:
            out.append(p)
    return out


def _build(voice_id, text=""):
    """Construct an OfflineTts for a pack, or raise. Caller is guarded."""
    import sherpa_onnx
    p = _pack(voice_id)
    if p is None:
        # No voice named: prefer the one that SPEAKS THE TEXT'S LANGUAGE, then fall
        # back to the first pack so a single-voice install still needs no configuration.
        packs = discover_packs()
        if not packs:
            raise RuntimeError("no voice pack installed")
        same = voices_for_lang(guess_lang(text))
        p = same[0] if same else packs[0]
    d = p["root"]
    tokens = os.path.join(d, "tokens.txt")
    espeak = os.path.join(d, "espeak-ng-data")
    cfg = sherpa_onnx.OfflineTtsConfig(
        model=sherpa_onnx.OfflineTtsModelConfig(
            vits=sherpa_onnx.OfflineTtsVitsModelConfig(
                model=p["model"],
                tokens=tokens if os.path.isfile(tokens) else "",
                data_dir=espeak if os.path.isdir(espeak) else ""),
            num_threads=2),
        rule_fsts="", max_num_sentences=0)
    return sherpa_onnx.OfflineTts(cfg), p


def synthesise(text, voice_id="", data_dir=""):
    """Speak `text` to a wav. ALWAYS returns a dict; never raises.

    Success: {ok: True, file, path, seconds, voice}
    Failure: {ok: False, error}  — the caller shows a line and moves on.
    """
    def _go():
        if not text or not str(text).strip():
            return {"ok": False, "error": "nothing to speak"}
        out_dir = data_dir or os.path.expanduser("~/.longrun/data")
        os.makedirs(out_dir, exist_ok=True)
        tts, p = _build(voice_id, text)
        audio = tts.generate(str(text))
        samples = getattr(audio, "samples", None)
        rate = int(getattr(audio, "sample_rate", 0) or 0)
        if not samples or rate <= 0:
            return {"ok": False, "error": "engine produced no audio"}
        fname = "tts-%s.wav" % uuid.uuid4().hex[:8]
        path = os.path.join(out_dir, fname)
        try:
            import soundfile as sf
            sf.write(path, samples, rate)
        except Exception:  # noqa: BLE001 — fall back to a hand-rolled 16-bit wav
            import struct
            import wave
            with wave.open(path, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(rate)
                w.writeframes(b"".join(
                    struct.pack("<h", max(-32768, min(32767, int(s * 32767))))
                    for s in samples))
        return {"ok": True, "file": fname, "path": path,
                "seconds": round(len(samples) / float(rate), 2),
                "voice": p["id"]}
    return _safe(lambda: _go(), {"ok": False, "error": "voice layer failed"})
