#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (live voice mode must never be ON and DEAD at the same time.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""a1983ec7c099 — live voice mode must never be ON and DEAD at the same time.

2026-12-05 (operator, screenshot attached): the hold gesture DID enter live mode —
the chat printed "live voice mode ON" and the button lit up — the operator spoke and
NOTHING happened, with no error anywhere.

The mode was lit and deaf, for three independent reasons:

  A) `_liveStart()` is entered from inside a `setTimeout` (the 550 ms hold) and then
     AWAITS getUserMedia. The user gesture is gone by the time the AudioContext is
     constructed, so a browser may create it SUSPENDED — and a suspended context
     never calls `onaudioprocess`: zero frames, zero VAD, zero error. `ctx.resume()`
     did not exist in the file at all (grep count was 0).
  B) `node.connect(ctx.destination)` wired the MICROPHONE into the SPEAKERS: the
     operator's own voice came out of the laptop and was recorded again, a real
     acoustic loop that also feeds the VAD its own output.
  C) every early exit of `_liveFinishUtterance` was SILENT (too short, too quiet), so
     a captured utterance could end with nothing in the chat — indistinguishable from
     a broken feature.

Run: python tests/acceptance/a1983ec7c099_live_voice_silent_death.py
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


def between(start_marker, end_marker, src=None):
    src = ui if src is None else src
    i = src.find(start_marker)
    if i < 0:
        return ""
    j = src.find(end_marker, i + len(start_marker))
    return src[i:(j if j >= 0 else len(src))]


start = between("async function _liveStart()", "function _liveStop()")
frame = between("function _liveFrame(", "function _liveTurnRunning(")
finish = between("function _liveFinishUtterance(", 'if ($("speakBtn"))')

# =====================================================================
# A. a SUSPENDED AudioContext is the silent killer — resume it, then PROVE it
# =====================================================================
check("A1 _liveStart was found", bool(start), start[:60])
check("A2 it RESUMES a suspended audio context", "ctx.resume()" in start,
      re.search(r"ctx\.resume\(\)", start).group(0) if "ctx.resume()" in start else "")
check("A3 it checks the context STATE, not just assumes", 'ctx.state' in start)
# Telling the operator "ON" while the context is suspended is the exact reported bug.
check("A4 a non-running context is REPORTED, not silently accepted",
      re.search(r'ctx\.state !== "running"', start) is not None and "could not start" in start)
# The order matters: resume BEFORE building the graph and announcing.
i_resume = start.find("ctx.resume()")
i_connect = start.find("createMediaStreamSource")
i_on = start.find("live voice mode ON")
check("A5 resume happens BEFORE the graph is built", 0 <= i_resume < i_connect,
      "resume@%d graph@%d" % (i_resume, i_connect))
check("A6 resume happens BEFORE the ON announcement", 0 <= i_resume < i_on,
      "resume@%d announce@%d" % (i_resume, i_on))

# =====================================================================
# B. a microphone must never be played back into the speakers
# =====================================================================
# Strip comments first: the FIX explains the old defect by quoting it, so a naive
# substring search matches the explanation and fails on correct code (this test did).
# A regex cannot strip block comments safely: the note below quotes the DEFECT by name
# inside `/* ... */`, and an inner `);` ends the match early, so the quoted text leaked
# into "code" and failed on correct code. Decide per LINE: a line is code only when it
# is not inside a block comment and does not itself start a comment.
code_lines, _in_block = [], False
for _ln in ui.splitlines():
    _s = _ln.strip()
    if _in_block:
        if "*/" in _s:
            _in_block = False
        continue
    if _s.startswith("/*"):
        if "*/" not in _s:
            _in_block = True
        continue
    if _s.startswith("//") or _s.startswith("*"):
        continue
    code_lines.append(_ln)
code_only = "\n".join(code_lines)
check("B1 the mic is NOT wired straight to ctx.destination",
      "node.connect(ctx.destination)" not in code_only,
      "in comments only: %s" % ("node.connect(ctx.destination)" in ui))
check("B2 a zero-gain sink keeps the graph pulled",
      "createGain()" in start and "gain.value = 0" in start)
check("B3 the sink reaches the destination (silently)", "sink.connect(ctx.destination)" in start)

# =====================================================================
# C. proof of life: frames must actually arrive, or the operator is told
# =====================================================================
check("C1 the frame loop COUNTS frames", re.search(r"st\.frames = \(st\.frames \|\| 0\) \+ 1", frame) is not None)
check("C2 a watchdog reports a mic that produces no frames",
      "NO audio frames" in start)
check("C3 the watchdog only fires while STILL in the same mode",
      re.search(r"if \(_live !== st\) return;", start) is not None)
check("C4 it fires quickly (about a second), not after minutes", "}, 1000);" in start)

# =====================================================================
# D. no silent dead ends: each early return names its reason
# =====================================================================
check("D1 _liveFinishUtterance was found", bool(finish), finish[:60])
m_too_short = re.search(r"if \(ms < LIVE_MIN_MS\) \{", finish)
m_too_quiet = re.search(r"if \(peak < \(st\.gate \|\| LIVE_SPEECH_RMS\)\) \{", finish)
check("D2 the too-short exit SPEAKS", m_too_short is not None and "too short" in finish)
check("D3 the too-quiet exit SPEAKS", m_too_quiet is not None and "too quiet" in finish)
check("D4 neither early exit is a bare `return` any more",
      "if (ms < LIVE_MIN_MS) return;" not in finish
      and "if (peak < (st.gate || LIVE_SPEECH_RMS)) return;" not in finish)
# The values have to be in the message, or the operator still cannot tell what happened.
check("D5 the too-short message carries the measured duration", "Math.round(ms)" in finish)
check("D6 the quiet message carries the peak AND the gate",
      "peak.toFixed(4)" in finish and ".toFixed(4) + \") — nothing was sent." in finish)

# =====================================================================
# E. the mode still enters and leaves on the same control
# =====================================================================
check("E1 a hold still enters live mode", "_liveStart()" in ui)
check("E2 a hold while live still leaves it", "_liveStop()" in ui)
check("E3 the ON announcement is still made", "live voice mode ON" in start)

# =====================================================================
# F. the whole script still parses, and the fix is where it claims to be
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
    check("F2 there is at least one inline script", len(blocks) >= 1, len(blocks))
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
    check("F3 every inline script parses", all_ok, "; ".join(errs)[:400])

print()
passed = sum(1 for r in RESULTS if r)
print("a1983ec7c099: %d/%d PASS" % (passed, len(RESULTS)))
sys.exit(0 if passed == len(RESULTS) else 1)
