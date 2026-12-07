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


def _prettify(name):
    """`it_IT-paola-medium` -> `Paola (it_IT, medium)` — readable, not clever."""
    parts = name.replace("-", "_").split("_")
    if len(parts) >= 3:
        lang = parts[0] + "_" + parts[1] if len(parts[1]) == 2 else parts[0]
        who = parts[2]
        size = parts[3] if len(parts) > 3 else ""
        label = who.replace("_", " ").title()
        extra = ", ".join(x for x in (lang, size) if x)
        return "%s (%s)" % (label, extra) if extra else label
    return name.replace("_", " ").replace("-", " ").title()


def engine_available():
    """True only when the OPTIONAL python package is importable. No side effects."""
    def _go():
        import sherpa_onnx  # noqa: F401
        return True
    return _safe(_go, False)


def list_voices():
    """The voice catalogue. Always answers a dict; never raises."""
    def _go():
        packs = discover_packs()
        have_engine = engine_available()
        voices = [{
            "id": p["id"],
            "label": p["label"],
            "engine": "sherpa-onnx",
            "bytes": p["bytes"],
            "usable": bool(have_engine),
        } for p in packs]
        return {
            "ok": True,
            "enabled": bool(have_engine and voices),
            "engine": "sherpa-onnx" if have_engine else "",
            "engine_installed": have_engine,
            "voices": voices,
            "reason": ("" if have_engine and voices else
                       ("no sherpa-onnx package" if not have_engine else
                        "no voice pack installed (set LONGRUN_TTS_DIR)")),
        }
    return _safe(_go, {"ok": False, "enabled": False, "engine": "",
                       "engine_installed": False, "voices": [],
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
