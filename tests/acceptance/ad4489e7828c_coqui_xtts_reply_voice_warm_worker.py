#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (longrun replies in a high-quality Coqui XTTS v2 voice, without torch) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""ad4489e7828c — longrun replies in a high-quality Coqui XTTS v2 voice, without torch
in the harness and without a 45-second wait on every reply.

2026-12-19 (operator): "instead, cohere, a model very tight. Which has voices in Italian
and English, very quality. Used by Voxster ... The technical details are now to download,
and on board." and the decisive "Its not commercial longrun so use coqui". "cohere" was
Coqui XTTS v2 (CPML non-commercial weights — acceptable because Longrun is not
commercial).

MEASURED on this box (GB10, torch 2.11.0+cu128, coqui-tts 0.29.0):
    XTTS v2 cold load (weights -> GPU)   -> 44.8 s
    Italian sentence, warm               ->  2.18 s
    English sentence, warm               ->  0.94 s
The LOAD dominates, so spawning the engine per reply (~45 s each) is unusable: the model
must stay WARM in a long-lived child, exactly like `stt_worker`.

WHAT IS PINNED HERE:
  A) the worker is a real, parseable module that runs as a child and keeps the model warm;
  B) XTTS needs torch, so it lives in a SEPARATE process on the Coqui venv's interpreter —
     the harness must never import torch, and the interpreter is resolved by config, never
     a machine path baked into the repo;
  C) the reply seam chooses Coqui XTTS when it is onboarded, and STILL falls back to the
     piper pack when it is not (a reply must never be lost because an engine is missing);
  D) the child answers speaker/reference-clip requests, using the model's OWN first
     speaker when neither is named;
  E) the config, the Settings panel and the routes agree on the ONE engine rule;
  F) everything still parses (Python + the SPA).

Run: python3 tests/acceptance/ad4489e7828c_coqui_xtts_reply_voice_warm_worker.py
"""
import ast
import os
import re
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read_spa(_root):
    """index.html plus the extracted assets as one source string (house helper)."""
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


SRC = os.path.join(REPO, "src")
WORKER = os.path.join(SRC, "longrun", "util", "tts_worker.py")
VOICE = os.path.join(SRC, "longrun", "util", "voice.py")
VOICES = os.path.join(SRC, "longrun", "util", "tts_voices.py")
SETTINGS = os.path.join(SRC, "longrun", "core", "settings.py")
HTTP = os.path.join(SRC, "longrun", "core", "httpapi.py")
CFG = os.path.join(REPO, "config", "voice.yaml")

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def read(p):
    return open(p, encoding="utf-8").read() if os.path.isfile(p) else ""


worker = read(WORKER)
voice = read(VOICE)
voices = read(VOICES)
settings = read(SETTINGS)
http = read(HTTP)
cfg = read(CFG)

# =====================================================================
# A. the worker exists and is a real, parseable, warm child
# =====================================================================
check("A1 tts_worker.py exists", bool(worker), WORKER)
try:
    ast.parse(worker)
    _ok = True
except SyntaxError as e:
    _ok = False
check("A2 it parses", _ok)
check("A3 it can be run as a child process", '"--child"' in worker)
check("A4 the model is loaded ONCE, then it says ready",
      worker.count("TTS(a.model)") >= 1 and 'reply({"ready": True' in worker)
check("A5 it prefers the GPU when CUDA is there", "torch.cuda.is_available()" in worker)
check("A6 a GPU that cannot hold it falls back to a CPU retry",
      'TTS(a.model).to("cpu")' in worker or "cpu retry" in worker)
check("A7 the child speaks one JSON object per line",
      "json.dumps" in worker and "sys.stdout.flush()" in worker)
check("A8 an empty request is an ERROR, never a hang", '{"id": rid, "error": "text required"}' in worker)
check("A9 the TOS prompt is pre-accepted for the pipe",
      "COQUI_TOS_AGREED" in worker)
# A machine-specific absolute path in the repo is forbidden by the project rules.
check("A10 no hard-coded home path in the worker",
      re.search(r"/home/[a-z]+/", worker) is None)

# =====================================================================
# B. the warm-worker PARENT: spawn, pipe, reuse, evict, prewarm
# =====================================================================
check("B1 it spawns the module as a child on the resolved interpreter",
      '"longrun.util.tts_worker", "--child"' in worker.replace("'", '"'))
check("B2 it PREPENDS the package root to PYTHONPATH (the fix whisper needed)",
      'env["PYTHONPATH"] = pkg_root' in worker)
check("B3 the interpreter is resolved by config, never hard-coded",
      "LONGRUN_XTTS_PY" in worker and "xtts_python()" in worker)
check("B4 the reply carries file + seconds, not a bare path",
      "_wav_info(" in worker and '"file": fname, "seconds": seconds' in worker)
check("B5 an idle child is evicted so it cannot hold VRAM for hours",
      "LONGRUN_TTS_IDLE" in worker and "def _reap_once(" in worker)
check("B6 the eviction loop runs in a daemon thread", "tts-idle-reaper" in worker
      and "daemon=True" in worker)
check("B7 the worker is stopped on shutdown", "shutdown.register" in worker)
check("B8 a crash cools down before a respawn storm can start",
      "_RESPAWN_BACKOFF" in worker and "_DEAD_AT" in worker)
check("B9 prewarm runs in a BACKGROUND thread (never blocks a request)",
      "def prewarm(" in worker and "tts-prewarm" in worker)
check("B10 OFF means no local model, even if one is configured",
      'LONGRUN_OFFLINE' in worker and "return False" in worker)

# =====================================================================
# C. the reply seam: Coqui when onboarded, piper otherwise, never a lost reply
# =====================================================================
check("C1 there is ONE engine rule", "def _reply_engine(" in voice)
check("C2 auto prefers XTTS only when it is available",
      "tts_worker.available()" in voice and 'return "xtts" if' in voice)
check("C3 an EXPLICIT piper pack the operator named wins",
      "if reply_voice():" in voice and 'return "piper"' in voice)
check("C4 an XTTS failure falls back to piper (publish + continue)",
      "voice.tts.fallback" in voice and "tts_voices.synthesise" in voice)
check("C5 voice_tts routes through the engine rule and keeps its contract",
      "def voice_tts(" in voice and 'r = voice_reply(text)' in voice
      and 'return {"path": r["path"], "file": r["file"], "seconds": r["seconds"]}' in voice)
check("C6 voice_reply keeps the {ok, file, path, seconds, voice} shape",
      "def voice_reply(" in voice and '"ok": True,' in voice and '"file": r.get("file")' in voice)
check("C7 stt_config carries the engine + the four XTTS keys",
      all(k in voice for k in ('"tts_engine":', '"xtts_speaker":',
                               '"xtts_ref_wav":', '"xtts_python":')))
check("C8 xtts_python reads LONGRUN_XTTS_PY first, then the config key",
      "os.environ.get(\"LONGRUN_XTTS_PY\"" in voice
      and 'return stt_config().get("xtts_python")' in voice)
check("C9 the catalogue counts XTTS as a way the server can speak",
      "def xtts_available(" in voices and '"xtts": xtts' in voices
      and "enabled = piper_ok or xtts" in voices)

# =====================================================================
# D. the child answers speaker / cloning requests
# =====================================================================
check("D1 a reference clip CLONES the voice", 'kwargs["speaker_wav"] = ref' in worker)
check("D2 a named speaker is used when there is no clip", 'kwargs["speaker"] = speaker' in worker)
check("D3 with neither, the model's OWN first speaker is used",
      "_speakers" in worker and "kwargs[\"speaker\"] = _speakers[0]" in worker)

# =====================================================================
# E. config, Settings and routes agree on the ONE engine rule
# =====================================================================
check("E1 config/voice.yaml documents and defaults the new keys",
      all(("%s:" % k) in cfg for k in
          ("tts_engine", "xtts_python", "xtts_speaker", "xtts_ref_wav")))
check("E2 Settings exposes the engine + the XTTS keys",
      all(('_f("%s"' % k) in settings for k in
          ("tts_engine", "xtts_python", "xtts_speaker", "xtts_ref_wav")))
check("E3 the say route routes through the engine rule, not straight to the pack",
      "voice_reply(" in http and "_tv.synthesise(" not in http[http.find("/api/voice/replies/say"):
                                                              http.find("/api/voice/replies/say") + 900])
check("E4 opening the voice catalogue prewarms XTTS, guarded",
      re.search(r"try:\s*\n\s*from longrun\.util import tts_worker as _tw", http) is not None)

# =====================================================================
# F. everything still parses
# =====================================================================
for label, path in (("worker", WORKER), ("voice", VOICE), ("tts_voices", VOICES),
                    ("settings", SETTINGS), ("httpapi", HTTP)):
    src = read(path)
    ok, detail = True, ""
    try:
        ast.parse(src)
    except SyntaxError as e:
        ok, detail = False, str(e)
    check("F %s parses" % label, ok, detail)

node = None
for cand in ("node", os.path.expanduser("~/.local/bin/node")):
    try:
        if subprocess.run([cand, "--version"], capture_output=True).returncode == 0:
            node = cand
            break
    except Exception:
        pass
ui = _read_spa(REPO)
if node and ui:
    blocks = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", ui, re.S)
    all_ok, errs = True, []
    for idx, b in enumerate(blocks):
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as tf:
            tf.write(b)
            p = tf.name
        try:
            r = subprocess.run([node, "--check", p], capture_output=True, text=True)
        finally:
            try:
                os.unlink(p)
            except OSError:
                pass
        if r.returncode != 0:
            all_ok = False
            errs.append("block %d: %s" % (idx, (r.stderr or "")[:200]))
    check("F webui scripts parse", all_ok, "; ".join(errs)[:300])

print()
passed = sum(1 for r in RESULTS if r)
print("ad4489e7828c: %d/%d PASS" % (passed, len(RESULTS)))
sys.exit(0 if passed == len(RESULTS) else 1)
