#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (live voice mode: a conversation, not a button that lights up.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""185a63d0d2a8 — live voice mode: a conversation, not a button that lights up.

2026-12-05 (operator): "quella dovrebbe fare la stessa cosa che fa il microfono per
quanto concerne il mio input ma deve entrare in una nuova modalita della quale noi
possiamo dialogare solo a voce ... una chat in cui io ti posso interrompere mentre
parli mentre tu mi rispondi".

Live mode was built and NEVER WORKED, for four independent reasons that all hid
behind a trailing `.catch()`:

  A) `_encodeWav` was CALLED and never DEFINED — a TypeError one line before the
     upload, so no utterance ever became a request ("parlo, lampeggia, e non parte
     mai niente");
  B) `gate` in `_liveFinishUtterance` was a free variable (`const` local to
     `_liveFrame`), so the peak test threw where the encoder did not;
  C) the answer was never SPOKEN in live mode: `_speakLastAnswer` and `_speakText`
     both gated on `_speakOn` alone and live mode never set it — with no audio
     coming out there is nothing to interrupt, so barge-in could not be observed;
  D) with no echo guard the assistant hears its OWN voice through the speaker and
     cancels itself ("self barge-in") — the failure that makes a speaker-based voice
     agent unusable, and the reason a headset appeared to "fix" it.

This test pins the CONTRACT, and where it can it EXECUTES the real code instead of
grepping for it: A is proven by running `_encodeWav` under node and decoding the
bytes back.

Run: python tests/acceptance/185a63d0d2a8_live_voice_chat.py
"""
import json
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


def between(start_marker, end_marker, src=None):
    """The text from start_marker up to the next end_marker (or EOF)."""
    src = ui if src is None else src
    i = src.find(start_marker)
    if i < 0:
        return ""
    j = src.find(end_marker, i + len(start_marker))
    return src[i:(j if j >= 0 else len(src))]


# =====================================================================
# A. the WAV encoder EXISTS, and it really produces a playable WAV
# =====================================================================
# 2026-12-05: the call site existed for a whole session with no definition behind it.
fn = between("function _encodeWav(", "\n}")
check("A1 _encodeWav is DEFINED, not merely called", bool(fn), fn[:80])
check("A2 it writes a RIFF header", 'str(0, "RIFF")' in fn)
check("A3 it declares 16-bit mono PCM",
      "setUint16(20, 1, true)" in fn and "setUint16(34, 16, true)" in fn)
check("A4 it clamps before scaling (a hot mic cannot wrap)",
      "Math.max(-1, Math.min(1," in fn)
check("A5 it returns an audio/wav Blob", 'type: "audio/wav"' in fn)

# Run the REAL function under node and decode its bytes back. A grep can only prove a
# string is present; this proves the bytes are a WAV the transcriber can read.
node = None
for cand in ("node", os.path.expanduser("~/.local/bin/node")):
    try:
        if subprocess.run([cand, "--version"], capture_output=True).returncode == 0:
            node = cand
            break
    except Exception:
        pass
check("A6 node is available for the functional check", bool(node), node)

wav_ok = False
wav_detail = "skipped (no node)"
if node:
    script = r"""
const src = require('fs').readFileSync(process.argv[2], 'utf8');
const i = src.indexOf('function _encodeWav(');
let d = 0, j = src.indexOf('{', i);
for (let k = j; k < src.length; k++) {
  if (src[k] === '{') d++;
  else if (src[k] === '}') { d--; if (d === 0) { j = k + 1; break; } }
}
eval(src.slice(i, j));
const rate = 16000, n = 1600;
const s = new Float32Array(n);
for (let k = 0; k < n; k++) s[k] = Math.sin(2 * Math.PI * 440 * k / rate) * 0.5;
const blob = _encodeWav(s, rate);
blob.arrayBuffer().then((ab) => {
  const b = Buffer.from(ab);
  console.log(JSON.stringify({
    size: b.length,
    riff: b.toString('ascii', 0, 4),
    wave: b.toString('ascii', 8, 12),
    fmt: b.toString('ascii', 12, 16),
    data: b.toString('ascii', 36, 40),
    riffSize: b.readUInt32LE(4),
    channels: b.readUInt16LE(22),
    rate: b.readUInt32LE(24),
    bitrate: b.readUInt32LE(28),
    bits: b.readUInt16LE(34),
    dataSize: b.readUInt32LE(40),
    type: blob.type,
    // A single sample is NOT a signal test: 440 Hz at 16 kHz lands on a zero
    // crossing every 400 samples (440*400/16000 = 11 whole periods), so the first
    // version of this check read 0 from a perfectly good encoder. Report the PEAK
    // of the whole buffer instead.
    peak: (() => { let m = 0; for (let k = 0; k < n; k++) m = Math.max(m, Math.abs(b.readInt16LE(44 + k * 2))); return m; })(),
    nonzero: (() => { let c = 0; for (let k = 0; k < n; k++) if (b.readInt16LE(44 + k * 2) !== 0) c++; return c; })()
  }));
});
"""
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as tf:
        tf.write(script)
        js = tf.name
    try:
        r = subprocess.run([node, js, _spa_tmp(REPO)], capture_output=True, text=True, timeout=60)
    finally:
        try:
            os.unlink(js)
        except OSError:
            pass
    if r.returncode != 0:
        wav_detail = (r.stderr or "")[:300]
    else:
        try:
            d = json.loads(r.stdout.strip().splitlines()[-1])
            expect = 44 + 1600 * 2
            wav_ok = (d["riff"] == "RIFF" and d["wave"] == "WAVE" and d["fmt"] == "fmt "
                      and d["data"] == "data" and d["size"] == expect
                      and d["riffSize"] == expect - 8 and d["dataSize"] == 1600 * 2
                      and d["channels"] == 1 and d["rate"] == 16000
                      and d["bitrate"] == 32000 and d["bits"] == 16
                      and d["type"] == "audio/wav"
                      # 1592 of 1600: the missing 8 are the sine crossing zero,
                      # which int16 rounds to exactly 0. Requiring 1600 would fail
                      # on a CORRECT encoder.
                      and 16000 < d["peak"] <= 16384 and d["nonzero"] >= 1500)
            wav_detail = d
        except Exception as e:
            wav_detail = "decode failed: %r (%s)" % (e, (r.stdout or "")[:200])
check("A7 the bytes are a real WAV: header, sizes, rate, mono, 16-bit, tone present",
      wav_ok, wav_detail)

# =====================================================================
# B. the peak gate is read off the STATE, not a variable out of scope
# =====================================================================
fin = between("function _liveFinishUtterance(", "function _liveTurnRunning(")
check("B1 _liveFinishUtterance was found", bool(fin), fin[:60])
check("B2 it reads the gate from the state object", "st.gate" in fin)
peak = re.search(r"if \(peak <[^\n]*", fin)
check("B3 no bare `gate` free variable on the peak test",
      peak is not None and "peak < gate" not in peak.group(0),
      peak.group(0) if peak else "")

# =====================================================================
# C. live mode SPEAKS: an answer that is silent cannot be interrupted
# =====================================================================
speak_text = between("function _speakText(", "function _speakLastAnswer(")
speak_last = between("function _speakLastAnswer(", "/* =====")
check("C1 _speakText is enabled by live mode, not only by the toggle",
      "_liveOn" in speak_text, speak_text[:200])
check("C2 _speakLastAnswer is enabled by live mode too", "_liveOn" in speak_last,
      speak_last[:200])
check("C3 the reply-voice toggle still works on its own", "_speakOn" in speak_text)

# =====================================================================
# D. the echo guard: full duplex without the agent interrupting itself
# =====================================================================
check("D1 an echo multiplier constant exists", "LIVE_ECHO_MULT" in ui)
check("D2 a consecutive-frame requirement exists", "LIVE_ECHO_FRAMES" in ui)
check("D3 a grace window after play() exists", "LIVE_ECHO_GRACE_MS" in ui)
check("D4 the grace window CLOSES the gate entirely (Infinity)",
      re.search(r"gate = Infinity", ui) is not None)
check("D5 while speaking the gate is RAISED by the multiplier",
      re.search(r"gate = \(st\.gate \|\| LIVE_SPEECH_RMS\) \* LIVE_ECHO_MULT", ui) is not None)
check("D6 barge-in needs MORE frames than ordinary speech",
      "LIVE_ECHO_FRAMES : LIVE_START_FRAMES" in ui)
# The capture path must NOT inherit the raised gate, or a real interruption that only
# barely beats the leak is dropped and the operator talks into a machine that ignores it.
check("D7 capturing the utterance uses the UNRAISED gate",
      re.search(r"if \(rms > \(st\.gate \|\| LIVE_SPEECH_RMS\) \|\| st\.speaking\)", ui) is not None)
check("D8 the guard is documented as self-barge-in",
      "self barge-in" in ui or "self-barge-in" in ui)

# =====================================================================
# E. the cancel path: silence the speaker FIRST, then abort the server
# =====================================================================
frame = between("function _liveFrame(", "function _liveTurnRunning(")
i_stop = frame.find("_stopSpeaking()")
i_abort = frame.find("/api/chat/abort")
check("E1 the frame loop stops the audio", i_stop >= 0)
check("E2 it aborts the server turn", i_abort >= 0)
check("E3 the client is silenced BEFORE the round trip", 0 <= i_stop < i_abort,
      "stop@%d abort@%d" % (i_stop, i_abort))
# A barge-in that only fires when a turn is running would miss a spoken reply whose
# turn already ended — the audio is still playing, so the audio is what must stop.
check("E4 the stop does not depend on a running turn",
      re.search(r"if \(st\.speechRun >= need && \(_speaking \|\| _liveTurnRunning\(\)\)\)", ui) is not None)

# =====================================================================
# F. the gesture: hold enters live mode, click leaves it
# =====================================================================
hold = between("_holdTimer = setTimeout(", "}, 550);")
check("F1 a hold of >= 550 ms enters live mode", "}, 550);" in ui and "_liveStart()" in hold,
      hold[:160])
check("F2 a hold while live LEAVES the mode", "_liveStop()" in hold)
check("F3 a click while live also leaves the mode",
      "if (_liveOn)" in between("_sb.onclick =", "};"))
check("F4 the button shows the mode (live / hearing classes)",
      re.search(r'classList\.toggle\("live", !!_liveOn\)', ui) is not None
      and re.search(r'classList\.toggle\("hearing"', ui) is not None)

# =====================================================================
# G. the upload is authorised and the language travels with it
# =====================================================================
up = between('fetch("/api/voice/stt"', "}).then((r) => {")
check("G1 the upload sends the bearer", "authHeaders()" in up, up[:200])
check("G2 the upload states the language", "X-STT-Lang" in up)
tail = between("function _liveFinishUtterance(", 'if ($("speakBtn"))')
check("G3 a refusal is VISIBLE to the operator, not swallowed",
      "transcription refused" in tail)
check("G4 a real answer STEERS a running turn", "/api/chat/steer" in tail)
check("G5 otherwise it sends a new message",
      re.search(r"\} else \{\n      send\(text\);", ui) is not None)

# =====================================================================
# H. the whole script still parses (the four defects all lived in here)
# =====================================================================
if node:
    blocks = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", ui, re.S)
    check("H0 there is at least one inline script block", len(blocks) >= 1, len(blocks))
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
    check("H1 every inline script parses", all_ok, "; ".join(errs)[:400])

print()
passed = sum(1 for r in RESULTS if r)
print("185a63d0d2a8: %d/%d PASS" % (passed, len(RESULTS)))
sys.exit(0 if passed == len(RESULTS) else 1)
