#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (stopping the voice must ACTUALLY stop it, and live mode must barge in.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""f383848a7aa7 — stopping the voice must ACTUALLY stop it, and live mode must barge in.

The operator reported two failures that only a real user finds:
  1) clicking the speaker again did NOT silence a playing reply — the code created an
     `Audio` object that was never appended to the DOM and then looked for it with
     `querySelectorAll("audio.lr-tts")`, which can never match. A no-op stop.
  2) there was no way to have a live conversation where starting to talk cuts the agent
     off (barge-in) instead of waiting for a turn to end.

These checks pin the MECHANISM, not the pixels:

  A) the audio is tracked by a live handle and stopped through it;
  B) the dead DOM query is gone from executable code;
  C) a click while speaking silences WITHOUT turning the feature off;
  D) live mode exists: a local VAD, a barge-in path, an abort, and steer-or-send;
  E) a hold gesture enters live mode while a short click keeps the toggle;
  F) everything still degrades: no mic/permission is surfaced, never thrown.

Run: python tests/acceptance/f383848a7aa7_voice_stop_and_live.py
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

# ---- A. a live handle, stopped directly ---------------------------------
check("A1 the playing reply is tracked in a variable",
      re.search(r"let _speaking = null", ui) is not None)
check("A2 _stopSpeaking pauses THAT object",
      re.search(r"function _stopSpeaking\(\)\s*\{[^}]*\.pause\(\)", ui, re.S) is not None)
check("A3 it is assigned when playback starts", "_speaking = a" in ui)

# ---- B. the dead query is gone from CODE (comments may mention it) ------
exec_lines = [ln for ln in ui.splitlines()
              if 'querySelectorAll("audio.lr-tts")' in ln and not ln.strip().startswith("//")]
check("B1 no executable querySelectorAll on a never-inserted Audio",
      not exec_lines, exec_lines[:2])

# ---- C. click-while-speaking silences, keeps the feature on -------------
click = ""
try:
    i = ui.index('_sb.onclick')
    click = ui[i:i + 1200]
except ValueError:
    pass
check("C1 a click while speaking stops the audio", "if (_speaking)" in click)
check("C2 and RETURNS before toggling the preference off",
      re.search(r"if \(_speaking\)\s*\{\s*_stopSpeaking\(\);\s*_speakPaint\(\);\s*return;", click) is not None)

# ---- D. live mode -------------------------------------------------------
check("D1 a local VAD exists (no server, no Google)",
      "function _liveRms" in ui and "function _liveFrame" in ui)
check("D2 it measures ENERGY and decides on a threshold",
      "LIVE_SPEECH_RMS" in ui and "Math.sqrt" in ui)
check("D3 barge-in stops the audio on the SAME frame",
      re.search(r"_stopSpeaking\(\);\s*\n?\s*if \(_liveTurnRunning\(\)\)", ui) is not None)
check("D4 it aborts the running turn server-side",
      "/api/chat/abort" in ui and "_liveTurnRunning" in ui)
check("D5 the utterance goes to the LOCAL whisper endpoint",
      "/api/voice/stt" in ui and "_encodeWav" in ui)
check("D6 a running turn is STEERED, otherwise a new message is sent",
      "/api/chat/steer" in ui and re.search(r"_liveTurnRunning\(\)\)\s*\{", ui) is not None)
check("D7 silence ENDS the utterance (finite, not endless recording)",
      "LIVE_END_MS" in ui)
check("D8 a max utterance length is enforced", "LIVE_MAX_MS" in ui)

# ---- E. the gesture -----------------------------------------------------
check("E1 a HOLD enters live mode", "pointerdown" in ui and "_liveStart" in ui)
check("E2 a short click still toggles spoken replies", "_wasHold" in ui)
check("E3 leaving the button cancels the hold (no stuck mode)",
      'addEventListener("pointerleave", _holdCancel)' in ui
      or 'addEventListener("pointercancel", _holdCancel)' in ui)
check("E4 live mode is visibly ON (it pulses, not just a tint)",
      "#speakBtn.live" in ui)

# ---- F. degradation -----------------------------------------------------
check("F1 a denied microphone is REPORTED, not thrown",
      # The old window (900 chars from any `_liveStart`) was measured against the
      # ORIGINAL short handler: a comment added inside `_liveStart` pushed the catch
      # past it, so this pin failed on a HEAD that was perfectly correct (verified on
      # a clean tree). Anchor on the FUNCTION and give the window room for comments —
      # the behaviour pinned is unchanged: a failed getUserMedia speaks, it does not throw.
      # 2026-12-05: the handler now contains NESTED try/catch blocks (the audio
      # context resume, the zero-gain sink), so "the first catch after _liveStart" is
      # no longer the microphone catch. Anchor on the OUTER handler's own comment and
      # require voiceHelp in its body — the pinned behaviour is unchanged: a failed
      # getUserMedia SPEAKS to the operator, it does not throw.
      re.search(r"catch \(e\) \{\s*//[^\n]*\n[\s\S]{0,400}voiceHelp\(",
                ui[ui.find("async function _liveStart()"):ui.find("function _liveStop()")]) is not None)
check("F2 live mode can be left from the same button",
      "_liveStop" in ui)

# ---- the whole inline script still parses -------------------------------
blocks = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", ui, re.S)
ok_js, detail = False, "no inline script"
if blocks:
    big = max(blocks, key=len)
    tmp = tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8")
    tmp.write(big)
    tmp.close()
    r = subprocess.run(["node", "--check", tmp.name], capture_output=True, text=True)
    ok_js = r.returncode == 0
    detail = (r.stderr or "").strip()[:300]
    os.unlink(tmp.name)
check("G1 the inline script still parses", ok_js, detail)

print("\nv1608: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
