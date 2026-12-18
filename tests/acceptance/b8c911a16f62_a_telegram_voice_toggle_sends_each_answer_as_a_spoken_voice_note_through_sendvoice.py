#!/usr/bin/env python3
"""b8c911a16f62 — `/voice` sends each answer as a spoken Telegram voice note.

2026-12-19 (operator: "rispondimi con voce voglio sentire"): the channel could only
send text and photos, so the server's own local TTS voice (sherpa-onnx + the piper
pack) had no way out to Telegram. A voice pref + a `sendVoice` upload close it:

  A) the `voice` pref exists in the binding (default OFF) and its toggle is documented;
  B) `client.BotClient.send_voice` posts to `sendVoice` with a voice multipart part;
  C) the `_Live` turn carries `voice_on` and `finish` calls `_send_voice_note` only
     when the pref is ON and the turn is not an error;
  D) the note is best effort: no voice pack / ffmpeg costs the note, never the answer.

Run: python3 tests/acceptance/b8c911a16f62_...py
"""
import ast
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1612-")
for name, tail in {
    "LONGRUN_DATA_DIR": "data", "LONGRUN_CONFIG_DIR": "cfg",
    "LONGRUN_SESSIONS_DIR": "sessions", "LONGRUN_GRAPH_DIR": "graphs",
    "LONGRUN_EDITS_DIR": "edits", "LONGRUN_RUNS_DIR": "runs",
    "LONGRUN_ROLES_DIR": "roles", "LONGRUN_COSTS_DIR": "costs",
    "LONGRUN_THREADS_DIR": "threads",
}.items():
    os.environ[name] = os.path.join(TMP, tail)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core.telegram import binding, channel, client  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


CH = os.path.join(REPO, "src", "longrun", "core", "telegram", "channel.py")
CL = os.path.join(REPO, "src", "longrun", "core", "telegram", "client.py")
with open(CH, encoding="utf-8") as fh:
    ch = fh.read()
with open(CL, encoding="utf-8") as fh:
    cl = fh.read()

# A. the pref exists, default OFF, and the toggle is documented
check("A1 'voice' is a binding pref", "voice" in binding.PREF_KEYS, binding.PREF_KEYS)
check("A2 the default is OFF", binding.empty()["prefs"].get("voice") is False,
      binding.empty()["prefs"])
check("A3 the /voice toggle is in the Telegram-only docs",
      '("voice",' in ch and "voice note" in ch)
check("A4 the toggling label names the voice",
      "voice replies" in ch)

# B. the client really posts sendVoice with a voice multipart part
check("B1 send_voice exists", "def send_voice(" in cl)
check("B2 it targets the sendVoice method", 'sendVoice' in cl)
check("B3 the multipart field is 'voice'", '"voice"' in cl)

# C. voice_on is read per turn and finish honours it
check("C1 the _Live carries voice_on", "self.voice_on" in ch)
check("C2 finish calls _send_voice_note only when voice_on",
      "if self.voice_on and not is_error:" in ch)
check("C3 an error turn sends no voice note",
      "if self.voice_on and not is_error:" in ch)

# D. best effort, never fatal
try:
    tree = ast.parse(ch)
except SyntaxError as exc:  # pragma: no cover
    check("D0 channel.py parses", False, exc)
    tree = None
if tree:
    fn = next((n for n in ast.walk(tree)
               if isinstance(n, ast.FunctionDef) and n.name == "_send_voice_note"), None)
    check("D1 the voice note is a real function", fn is not None)
    src = ast.get_source_segment(ch, fn) if fn is not None else ""
    check("D2 the synthesis is wrapped", "try:" in src and "except" in src)
    check("D3 the upload is wrapped too", src.count("except") >= 2)
    check("D4 it synthesises through the local TTS catalogue",
          "tts_voices.synthesise" in src)
    check("D5 it converts to OGG/Opus for Telegram", "libopus" in src)
    check("D6 it uses the bot client's send_voice", "send_voice" in src)

print("\nb8c911a16f62: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) and RESULTS else 1)
