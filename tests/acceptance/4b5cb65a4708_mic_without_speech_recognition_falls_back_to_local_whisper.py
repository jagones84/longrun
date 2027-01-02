#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (a browser with NO Web Speech API must still get a microphone.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""4b5cb65a4708 — a browser with NO Web Speech API must still get a microphone.

THE CASE (measured 2026-12-09). `micToggle()` had two dead ends and both ended in a
wall of instructions instead of a working microphone:

  * `!window.isSecureContext` -> probe the TLS port, and on a failed probe call
    `voiceHelp(...)` and RETURN. A fetch from an http page to a self-signed https port
    fails the certificate check, so the probe cannot succeed on a first visit.
  * `window.isSecureContext` true but `SpeechRecognition` absent (Firefox, a Chrome
    build without it) -> print "The browser Speech API is not available." and RETURN.

The local whisper recorder (`_sttFallback`) existed, was proven to work, and was
reachable ONLY from `_rec.onerror`. So a browser without the Web Speech API had no
voice at all while a working local path sat one branch away.

THE FIX. A missing recognizer routes to the local recorder, and the mic's own state
names the path that is live, so a failure is visible instead of silent.

Run: python tests/acceptance/4b5cb65a4708_mic_without_speech_recognition_falls_back_to_local_whisper.py
"""
import os
import re
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read_spa(_root):
    """index.html plus the extracted assets as one source string."""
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


UI = os.path.join(REPO, "webui", "index.html")

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


ui = _read_spa(REPO) if os.path.isfile(UI) else ""


# A check must judge CODE, not prose: a comment that MENTIONS the old behaviour is
# evidence the fix happened, not a regression. Strip comments before slicing.
def _strip_comments(_s):
    _s = re.sub(r"<!--.*?-->", "", _s, flags=re.S)
    _s = re.sub(r"/\*.*?\*/", "", _s, flags=re.S)
    # `//` starts a comment only when it is NOT part of a URL: `https://` inside a
    # string literal is payload, and stripping it corrupts the code being judged.
    _s = re.sub(r"(?<!:)//[^\n]*", "", _s)
    return _s


code = _strip_comments(ui)


# =====================================================================
# A. a missing recognizer is NOT a dead end
# =====================================================================
check("A1 micToggle is defined", "async function micToggle()" in ui)

# The `!SR` branch: the recognizer is absent. Slice it and judge what it DOES.
# Search INSIDE micToggle: the bare substring `if (!SR)` also occurs in voiceHelp as
# `} else if (!SR) {`, which comes FIRST in the file and is a different branch.
_mic = code.find("async function micToggle()")
_i = code.find("if (!SR)", _mic) if _mic >= 0 else -1
_nosr = code[_i:(_i + 420)] if _i >= 0 else ""
check("A2 the missing-recognizer branch exists", bool(_nosr), _nosr[:90])
check("A3 it routes to the LOCAL whisper recorder, not to a message",
      "_sttFallback(" in _nosr, _nosr[:200])
check("A4 it does NOT merely explain and return",
      not re.search(r'voiceHelp\([^)]*Speech API is not available[^)]*\);\s*return;', _nosr),
      _nosr[:200])

# =====================================================================
# B. the local recorder needs no Web Speech API at all
# =====================================================================
_f = ui.find("async function _sttFallback(why)")
_fb = ui[_f:(_f + 1400)] if _f >= 0 else ""
check("B1 it opens the microphone with getUserMedia", "getUserMedia" in _fb)
check("B2 it builds an AudioContext graph", "AudioContext" in _fb)
check("B3 it never touches SpeechRecognition", "SpeechRecognition" not in _fb)

# =====================================================================
# C. WHICH path is live is VISIBLE in the mic's own state
# =====================================================================
check("C1 the mic carries a path marker", "_micPath" in ui)
check("C2 the fallback sets it to the whisper path",
      re.search(r'_micPath\s*=\s*"whisper"', ui) is not None)
check("C3 the browser recognizer sets it to the browser path",
      re.search(r'_micPath\s*=\s*"browser"', ui) is not None)
check("C4 the marker is painted onto the button itself",
      "dataset.path" in ui and "function _micPaint" in ui)
check("C5 a path change is announced in the transcript",
      "_micPaint()" in _nosr or "who(" in _nosr, _nosr[:160])

# =====================================================================
# D. the night's voice work is not clobbered
# =====================================================================
check("D1 one _encodeWav definition", ui.count("function _encodeWav") == 1)
check("D2 the upload still carries the bearer", ui.count("authHeaders()") >= 2)
check("D3 live mode still has its start guard", "async function _liveStart()" in ui)
check("D4 the silence stop is still wired", "_recSilenceStop" in ui)

# =====================================================================
# E. the script still parses
# =====================================================================
node = None
for cand in ("node", os.path.expanduser("~/.local/bin/node")):
    try:
        if subprocess.run([cand, "--version"], capture_output=True).returncode == 0:
            node = cand
            break
    except Exception:
        pass
check("E1 node is available", bool(node), node)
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
    check("E2 every inline script parses", all_ok, "; ".join(errs)[:400])

print()
passed = sum(1 for r in RESULTS if r)
print("4b5cb65a4708: %d/%d PASS" % (passed, len(RESULTS)))
sys.exit(0 if passed == len(RESULTS) else 1)
