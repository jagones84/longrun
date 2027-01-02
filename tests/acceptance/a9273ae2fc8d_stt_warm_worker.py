#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the wait before my message must be human, not five seconds.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""a9273ae2fc8d — the wait before my message must be human, not five seconds.

2026-12-05 (operator): "dura troppo tempo l'ascolto a me prima di chiudere ... passa
troppo tempo da quando finisco di parlare a quando mi invii il messaggio ... vedi
online quali sono i tempi ottimali".

MEASURED, not guessed. The old path spawned the whisper CLI for every utterance:

    whisper tiny,  2 s of audio -> 2.70 s
    whisper tiny,  8 s of audio -> 2.60 s     <- CONSTANT: it was the MODEL LOAD
    whisper small, 2 s of audio -> 4.62 s     <- the configured model
    endpointing (LIVE_END_MS)   -> 0.90 s
    -------------------------------------------------
    stop speaking -> message appears: ~5.5 s

Published turn-taking numbers: the average HUMAN gap between turns is ~200 ms; fast
transactional agents endpoint at 300-400 ms, conversational ones at 500-700 ms; and a
response budget puts STT at 100-300 ms. 5.5 s is roughly 11x the whole budget.

The fix has two halves, and BOTH are pinned here:
  A) a PERSISTENT worker keeps whisper loaded (on the GPU this machine has):
     measured 0.17-0.19 s per utterance instead of 4.6 s;
  B) endpointing drops from 900 ms to 550 ms.

The fallback matters as much as the speed: no whisper venv, a dead child or a broken
GPU must degrade to the OLD slow path, never to "voice is broken".

Run: python tests/acceptance/a9273ae2fc8d_stt_warm_worker.py
"""
import ast
import os
import re
import subprocess
import sys
import tempfile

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
WORKER = os.path.join(SRC, "longrun", "util", "stt_worker.py")
VOICE = os.path.join(SRC, "longrun", "util", "voice.py")
HTTP = os.path.join(SRC, "longrun", "core", "httpapi.py")
UI = os.path.join(REPO, "webui", "index.html")

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


def read(p):
    return open(p, encoding="utf-8").read() if os.path.isfile(p) else ""


worker = read(WORKER)
voice = read(VOICE)
http = read(HTTP)
ui = _read_spa(REPO)

# =====================================================================
# A. the worker exists and is a real, parseable module
# =====================================================================
check("A1 stt_worker.py exists", bool(worker), WORKER)
try:
    ast.parse(worker)
    _ok_worker = True
except SyntaxError as e:
    _ok_worker = False
check("A2 it parses", _ok_worker)
check("A3 it can be run as a child process", '"--child"' in worker)
check("A4 the model is loaded ONCE, not per request",
      worker.count("load_model(") >= 1 and 'reply({"ready": True' in worker)
check("A5 it prefers the GPU when CUDA is there", "torch.cuda.is_available()" in worker)
check("A6 a GPU that cannot run the model falls back to CPU",
      'whisper.load_model(used, device="cpu")' in worker
      and 'device, fp16 = "cpu", False' in worker)
check("A7 the child speaks one JSON object per line",
      "json.dumps" in worker and "sys.stdout.flush()" in worker)
check("A8 a missing wav is an ERROR, never a hang", "wav not found" in worker)
check("A9 the venv is DERIVED from the whisper binary, not hard-coded",
      "_venv_python" in worker and "shebang" in worker.lower())
# A machine-specific absolute path in the repo is forbidden by the project rules.
check("A10 no hard-coded home path in the worker",
      re.search(r"/home/[a-z]+/", worker) is None)

# =====================================================================
# B. voice_stt prefers the warm path and ALWAYS keeps the CLI fallback
# =====================================================================
check("B1 voice_stt tries the warm worker", "stt_worker" in voice and "warm_transcribe" in voice)
# Search INSIDE voice_stt only: `import subprocess as sp` also appears earlier in the
# module (_whisper_style), so a file-wide find() compares against the wrong offset and
# fails on correct code — which is exactly what this check did.
_start = voice.find("def voice_stt(")
_end = voice.find("def voice_tts(", _start)
_body = voice[_start:_end] if _start >= 0 and _end > _start else ""
check("B2 the warm attempt comes BEFORE the CLI spawn",
      _body.find("warm_transcribe") >= 0
      and _body.find("warm_transcribe") < _body.find("import subprocess as sp"),
      "warm@%d cli@%d" % (_body.find("warm_transcribe"),
                          _body.find("import subprocess as sp")))
check("B3 a warm failure falls through to the CLI, it does not return an error",
      "voice.stt.fallback" in voice and 'return {"text": warm["text"]}' in voice)
check("B4 the old CLI path is still present as the fallback",
      '"--output_format", "txt"' in voice)
check("B5 the switch LONGRUN_STT_WARM can disable it", "LONGRUN_STT_WARM" in voice)
check("B6 the warm attempt happens INSIDE the same function as the CLI",
      voice.find("warm_transcribe") < voice.find("def voice_tts("))

# =====================================================================
# C. prewarm: the first sentence must not pay the load
# =====================================================================
check("C1 a prewarm entry point exists", "def prewarm(" in worker)
check("C2 it runs in a BACKGROUND thread (never blocks a request)",
      "threading.Thread" in worker and "daemon=True" in worker)
check("C3 it swallows failure (an optimisation, not a requirement)",
      re.search(r"def _run\(\):\s*\n\s*try:", worker) is not None)
check("C4 the voice catalogue GET triggers it",
      "prewarm" in http and "/api/voice/replies/voices" in http)
check("C5 the prewarm is guarded so a missing venv cannot break the route",
      re.search(r"try:\s*\n\s*from longrun\.util import stt_worker as _sw", http) is not None)

# =====================================================================
# D. endpointing: 550 ms, inside the conversational band
# =====================================================================
m = re.search(r"const LIVE_END_MS = (\d+);", ui)
check("D1 LIVE_END_MS is declared", m is not None, m.group(0) if m else "")
val = int(m.group(1)) if m else -1
check("D2 it is no longer 900 ms", val != 900, val)
check("D3 it sits inside the published conversational band 500-700 ms",
      500 <= val <= 700, val)
check("D4 it is still long enough not to cut an Italian comma pause (>=500)",
      val >= 500, val)
check("D5 the citation travels with the constant",
      "500-700" in ui and "200 ms" in ui)

# =====================================================================
# E. the numbers this test claims are the numbers that were measured
# =====================================================================
check("E1 the worker document records the measurement, not a guess",
      "2.70" in worker and "4.62" in worker)
check("E2 it explains WHY (constant time = a load, not inference)",
      "CONSTANT" in worker or "constant" in worker)

# =====================================================================
# F. everything still parses
# =====================================================================
for label, path in (("worker", WORKER), ("voice", VOICE), ("httpapi", HTTP)):
    src = read(path)
    ok = True
    detail = ""
    try:
        ast.parse(src)
    except SyntaxError as e:
        ok = False
        detail = str(e)
    check("F %s parses" % label, ok, detail)

node = None
for cand in ("node", os.path.expanduser("~/.local/bin/node")):
    try:
        if subprocess.run([cand, "--version"], capture_output=True).returncode == 0:
            node = cand
            break
    except Exception:
        pass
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
print("a9273ae2fc8d: %d/%d PASS" % (passed, len(RESULTS)))
sys.exit(0 if passed == len(RESULTS) else 1)
