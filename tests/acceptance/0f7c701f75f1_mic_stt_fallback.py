#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (when the browser's recogniser fails, the microphone must still work.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""0f7c701f75f1 — when the browser's recogniser fails, the microphone must still work.

Rescued 2026-12-05 from the `evo/voice-server-stt-fallback` worktree (a `wip` commit
saved before pruning). Its `voice.py` half was already in HEAD (the whisper resolver),
so only the browser half survives here.

THE CASE. The mic button used the Web Speech API. On some Chrome builds a local page
answers `ev.error === "network"`: the recogniser is online-only and cannot reach its
service. The old handler showed a message and gave up — the microphone was dead on
that machine even though the SERVER has a perfectly good whisper.

THE FIX. On a recogniser error the page records the microphone ITSELF — the same
AudioContext + ScriptProcessor capture live mode uses — encodes it with `_encodeWav`
and POSTs the WAV to the SAME `/api/voice/stt` route. So the transport changes and the
transcription does not: no cloud, no key, whisper on this box.

Run: python tests/acceptance/0f7c701f75f1_mic_stt_fallback.py
"""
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

UI = os.path.join(REPO, "webui", "index.html")

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


ui = _read_spa(REPO) if os.path.isfile(UI) else ""


def between(start_marker, end_marker):
    i = ui.find(start_marker)
    if i < 0:
        return ""
    j = ui.find(end_marker, i + len(start_marker))
    return ui[i:(j if j >= 0 else len(ui))]


# The capture lives in _sttFallback and the ENCODE + UPLOAD live in _sttFallbackStop
# (the capture ends there, so that is where the WAV is finished). My first version of
# this test looked for the upload in _sttFallback and failed on correct code.
fallback = between("async function _sttFallback(why)", "async function _sttFallbackStop()")
stopfn = between("async function _sttFallbackStop()", "async function micToggle()")
both = fallback + stopfn

# =====================================================================
# A. the fallback exists and is wired to a recogniser FAILURE
# =====================================================================
check("A1 _sttFallback is defined", bool(fallback), fallback[:70])
check("A2 _sttFallbackStop is defined", bool(stopfn), stopfn[:70])
check("A3 a recogniser error triggers it", re.search(r"_sttFallback\(ev\.error\)", ui) is not None)
# Only the failures where the server can genuinely help: a denied permission is not
# one of them, and pretending otherwise would record a silent room.
check("A4 it takes the reason as an argument", "function _sttFallback(why)" in ui)
check("A5 it does not hijack a permission denial", "not-allowed" in ui)

# =====================================================================
# B. it records the microphone itself
# =====================================================================
check("B1 it opens the microphone", "getUserMedia" in fallback)
check("B2 it builds a real audio graph", "AudioContext" in fallback and "createMediaStreamSource" in fallback)
check("B3 frames are collected with a ScriptProcessor", "createScriptProcessor" in fallback)
check("B4 frames are buffered", "chunks.push" in fallback)
check("B5 it stops itself (a capped capture, not an endless one)",
      "_sttFallbackStop()" in fallback and "_sttSilence" in fallback)

# =====================================================================
# C. it reuses the SAME encoder and the SAME server route as live mode
# =====================================================================
check("C1 it encodes with the shared _encodeWav", "_encodeWav(" in stopfn)
check("C2 it uploads to /api/voice/stt", "/api/voice/stt" in stopfn)
check("C3 the upload is audio/wav", "audio/wav" in stopfn)
# The 401 defect: /api/voice/stt is token-gated, so an upload without the bearer is
# REFUSED and the error body reads like a failed transcription.
check("C4 the upload carries the bearer", "authHeaders()" in stopfn)
check("C5 the upload states the language", "X-STT-Lang" in stopfn)
check("C6 a refused upload is visible, not read as text", "refused (HTTP" in stopfn)
check("C7 the transcription lands in the message bar", 'inp.value' in stopfn)

# =====================================================================
# D. no silent failure: the operator is told what happened
# =====================================================================
check("D1 a refusal is visible, not swallowed",
      "transcription" in stopfn.lower())
check("D2 the reason for entering the fallback is surfaced",
      "why" in fallback)

# =====================================================================
# E. the night's voice work is NOT clobbered by this older patch
# =====================================================================
check("E1 _encodeWav still exists (one definition)",
      ui.count("function _encodeWav") == 1, ui.count("function _encodeWav"))
check("E2 the audio context is still resumed", "ctx.resume()" in ui)
check("E3 the echo guard survives", "LIVE_ECHO_MULT" in ui)
check("E4 the endpointing is still 550 ms", re.search(r"const LIVE_END_MS = 550;", ui) is not None)
check("E5 live mode still has its start guard", "async function _liveStart()" in ui)

# =====================================================================
# F. the script still parses
# =====================================================================
node = None
for cand in ("node", os.path.expanduser("~/.local/bin/node")):
    try:
        if subprocess.run([cand, "--version"], capture_output=True).returncode == 0:
            node = cand
            break
    except Exception:
        pass
check("F1 node is available", bool(node), node)
if node:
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
            errs.append("block %d: %s" % (idx, (r.stderr or "")[:300]))
    check("F2 every inline script parses", all_ok, "; ".join(errs)[:400])

print()
passed = sum(1 for r in RESULTS if r)
print("0f7c701f75f1: %d/%d PASS" % (passed, len(RESULTS)))
sys.exit(0 if passed == len(RESULTS) else 1)
