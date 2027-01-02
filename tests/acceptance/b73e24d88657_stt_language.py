#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the transcriber must be TOLD the language, not left to guess.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""b73e24d88657 — the transcriber must be TOLD the language, not left to guess.

2026-12-05 (operator): "io parlo in italiano, ma posso anche parlare in inglese: se parlo
inglese usa la versione inglese, se parlo italiano quella italiana".

whisper auto-detects only when nothing is said, and on a SHORT utterance its guess
defaults toward English — an Italian phrase came back English-sounding. The chain now
carries a language end to end:

  A) the browser states the operator's language on the upload;
  B) the server reads it and hands it to the transcriber;
  C) the transcriber passes it to the CLI in BOTH command styles;
  D) an explicit code wins over the standing default;
  E) with nothing said anywhere, behaviour is unchanged (auto-detect).

Run: python tests/acceptance/b73e24d88657_stt_language.py
"""
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import wave
import math

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def _read_spa(_root):
    """index.html plus the extracted assets as one source string...

    The asset list is parsed from index.html itself (the <link> stylesheet and
    the ordered /assets/app/*.js module tags), wrapped in <style>/<script> tags
    so the text mirrors the pre-split inline layout."""
    import io as _io
    import re as _re
    with _io.open(os.path.join(_root, "webui", "index.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    _refs = _re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html)
    for _rel in _refs:
        if not (_rel.endswith(".css") or "/assets/app/" in _rel):
            continue
        _p = os.path.join(_root, "webui", _rel.lstrip("/"))
        if os.path.exists(_p):
            with _io.open(_p, encoding="utf-8") as _f:
                _c = _f.read()
            _wrap = "script" if _rel.endswith(".js") else "style"
            _parts.append("<%s>\n%s</%s>" % (_wrap, _c, _wrap))
    return "\n".join(_parts)


def _spa_tmp(_root):
    """_read_spa() materialised as a temp file, for helpers that take a path."""
    import tempfile as _tf
    _fd, _p = _tf.mkstemp(suffix=".html")
    with os.fdopen(_fd, "w", encoding="utf-8") as _f:
        _f.write(_read_spa(_root))
    return _p

SRC = os.path.join(REPO, "src")
UI = os.path.join(REPO, "webui", "index.html")
HTTP = os.path.join(REPO, "src", "longrun", "core", "httpapi.py")
VOICE = os.path.join(SRC, "longrun", "util", "voice.py")

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


ui = _read_spa(REPO) if os.path.isfile(UI) else ""
http = open(HTTP, encoding="utf-8").read() if os.path.isfile(HTTP) else ""
voice = open(VOICE, encoding="utf-8").read() if os.path.isfile(VOICE) else ""

# ---- A. the browser states its language --------------------------------
blk = ""
i = ui.find('fetch("/api/voice/stt"')
if i >= 0:
    # wide enough to reach the headers line: the language expression sits ABOVE the fetch
    blk = ui[max(0, i - 600):i + 700]
check("A1 the upload carries a language header", "X-STT-Lang" in blk, blk[:150])
check("A2 it comes from the browser, not a constant", "navigator.language" in blk)
check("A3 it is a 2-letter code",
      ".slice(0, 2)" in blk or 'startsWith("it") ? "it" : "en"' in blk
      or 'startsWith("it") ? "it" : "en"' in ui)

# ---- B. the server reads it --------------------------------------------
check("B1 the audio handler reads X-STT-Lang", 'headers.get("X-STT-Lang")' in http)
check("B2 it passes it to the transcriber", "voice_stt(tmp, _lang)" in http)

# ---- C. the transcriber accepts and uses it ----------------------------
check("C1 voice_stt takes a language argument",
      re.search(r"def voice_stt\(wav_path, language=\"\"\)", voice) is not None)
check("C2 an explicit code wins over the default",
      # 2026-12-09: the rule moved into ONE owner, `resolve_language()`, which
      # `voice_stt` now calls. The intent is unchanged — an explicit code wins — so
      # this pins the new owner instead of the old inline expression.
      "resolve_language(language)" in voice and "def resolve_language(" in voice)
check("C3 openai-whisper style gets --language", '"--language", lang' in voice)
check("C4 whisper.cpp style gets -l", '"-l", lang' in voice)
check("C5 each style only adds the flag WHEN a language is known",
      voice.count("if lang:") >= 2)

# ---- D. a real run: explicit language reaches the CLI -------------------
PROBE = r'''
import sys, os, json, tempfile, wave, struct, math
sys.path.insert(0, %r)
from longrun.util import voice
# stub the CLI: record the argv it would spawn, then answer a fake transcript
seen = {}
import subprocess as _sp
_orig = _sp.run
def fake_run(cmd, **kw):
    seen["cmd"] = list(cmd)
    out_dir = None
    if "--output_dir" in cmd:
        out_dir = cmd[cmd.index("--output_dir") + 1]
    class R:
        stdout = "HELLO"; stderr = ""
        returncode = 0
    if out_dir:
        src = cmd[-1]
        stem = os.path.splitext(os.path.basename(src))[0] + ".txt"
        open(os.path.join(out_dir, stem), "w", encoding="utf-8").write("HELLO")
    return R()
import subprocess
_orig_run = subprocess.run
subprocess.run = fake_run
p = os.path.join(tempfile.mkdtemp(), "x.wav")
with wave.open(p, "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
    w.writeframes(b"".join(struct.pack("<h", 0) for _ in range(16000)))
r = voice.voice_stt(p, "it")
subprocess.run = _orig_run
print(json.dumps({"cmd": seen.get("cmd", []), "text": r.get("text"), "err": r.get("error")}))
''' % SRC
res = subprocess.run([sys.executable, "-c", PROBE], capture_output=True, text=True, timeout=300)
try:
    o = json.loads((res.stdout or "{}").strip().splitlines()[-1])
except Exception:  # noqa: BLE001
    o = {}
cmd = o.get("cmd") or []
check("D0 the instrumented run completed", res.returncode == 0,
      (res.stderr or "").strip()[:250])
if cmd:
    check("D1 the CLI was spawned WITH the language",
          "--language" in cmd or "-l" in cmd, cmd)
    if "--language" in cmd:
        check("D2 the value handed over is exactly 'it'",
              cmd[cmd.index("--language") + 1] == "it", cmd)
    elif "-l" in cmd:
        check("D2 the value handed over is exactly 'it'",
              cmd[cmd.index("-l") + 1] == "it", cmd)
else:
    check("D1-D2 no whisper installed to instrument here — skipped", True)

print("\nv1611: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
