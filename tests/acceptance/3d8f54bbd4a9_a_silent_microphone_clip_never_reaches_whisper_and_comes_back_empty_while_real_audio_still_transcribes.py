#!/usr/bin/env python3
"""3d8f54bbd4a9 — a silent clip never reaches whisper; real audio still transcribes.

2026-12-18 (operator): a microphone capture of PURE SILENCE came back from whisper as
"Grazie a tutti." and was written into the message box, so a message was sent that was
never said. Whisper's own metrics do not separate silence from speech (no_speech_prob
0.0 on both, avg_logprob -0.218 silence / -0.126 real speech, compression_ratio 0.652),
so the gate sits on AUDIO ENERGY: `voice._wav_is_silent` + `_SILENCE_RMS_GATE` (0.005
RMS, measured: silence 0.000, 220 Hz tone 0.035, synthesised speech 0.131).

  A) a pure-silence wav -> voice_stt returns {'text': ''} and whisper is NEVER called;
  B) a non-silent wav DOES reach the transcriber (fail-open proof);
  C) a non-wav path does NOT raise and still reaches the transcriber (fail-open);
  D) the gate is a named, documented threshold in voice.py.

Run: python3 tests/acceptance/3d8f54bbd4a9_...py
"""
import math
import os
import struct
import sys
import tempfile
import wave

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


def _wav(path, seconds, amp=0.0):
    rate = 16000
    n = int(rate * seconds)
    if amp:
        frames = b"".join(
            struct.pack("<h", int(amp * 32767 * math.sin(2 * math.pi * 220 * i / rate)))
            for i in range(n))
    else:
        frames = b"\x00\x00" * n
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(frames)


from longrun.util import stt_worker, voice  # noqa: E402

VOICE = os.path.join(REPO, "src", "longrun", "util", "voice.py")

CALLS = []


def _fake_transcribe(wav_path, lang="", model="", device="auto", timeout=120.0):
    CALLS.append((wav_path, lang, model))
    return {"text": "REC"}


_real = stt_worker.warm_transcribe
stt_worker.warm_transcribe = _fake_transcribe
try:
    with tempfile.TemporaryDirectory() as td:
        silence = os.path.join(td, "silence.wav")
        tone = os.path.join(td, "tone.wav")
        _wav(silence, 8, 0.0)
        _wav(tone, 3, 0.05)

        # A. silence: empty text, whisper never called
        CALLS.clear()
        r = voice.voice_stt(silence, "it")
        check("A1 silence answers an empty text", r.get("text") == "", r)
        check("A2 silence never reached whisper", len(CALLS) == 0, CALLS)

        # B. real signal still transcribes
        CALLS.clear()
        r = voice.voice_stt(tone, "it")
        check("B1 a non-silent clip reaches the transcriber", len(CALLS) == 1, CALLS)
        check("B2 its text is returned", r.get("text") == "REC", r)

        # C. non-wav path fails OPEN (the existing pins hand voice_stt .py files)
        CALLS.clear()
        try:
            r = voice.voice_stt(VOICE, "it")
            raised = None
        except Exception as e:  # noqa: BLE001
            raised, r = e, None
        check("C1 a non-wav path does not raise", raised is None, raised)
        check("C2 a non-wav path reaches the transcriber", len(CALLS) == 1, CALLS)

        # D. the threshold is a NUMBER with a real boundary, not a comment
        gate = getattr(voice, "_SILENCE_RMS_GATE", None)
        check("D1 the threshold is a number in (0, 0.05)",
              isinstance(gate, float) and 0.0 < gate < 0.05, gate)
        check("D2 a clip just UNDER the gate is refused",
              voice._wav_is_silent(silence), "silence")
        check("D3 a clip just OVER the gate still transcribes",
              not voice._wav_is_silent(tone), "tone")
finally:
    stt_worker.warm_transcribe = _real

print("\n3d8f54bbd4a9: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
