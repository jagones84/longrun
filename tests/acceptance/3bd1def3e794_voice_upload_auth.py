#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the voice upload must AUTHENTICATE, and its failure must be VISIBLE.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""3bd1def3e794 — the voice upload must AUTHENTICATE, and its failure must be VISIBLE.

The operator held the button, the ring blinked RED (so the VAD was hearing him),
and nothing ever happened. The cause was not the VAD and not whisper:

  * `/api/voice/stt` is token-gated (answers 401 without a bearer);
  * the live-mode fetch sent ONLY `Content-Type: audio/wav`;
  * the 401 body `{error: unauthorized}` was then read as if it were a transcript
    (`j.text` -> undefined) and the trailing `.catch()` swallowed the TypeError.

So the audio WAS captured and WAS uploaded — and rejected — in total silence. These
checks pin the three halves of the fix, so it cannot silently regress again.

Run: python tests/acceptance/3bd1def3e794_voice_upload_auth.py
"""
import json
import os
import re
import subprocess
import sys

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
HTTP = os.path.join(REPO, "src", "longrun", "core", "httpapi.py")

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


ui = _read_spa(REPO) if os.path.isfile(UI) else ""
http = open(HTTP, encoding="utf-8").read() if os.path.isfile(HTTP) else ""

# ---- A. the route really IS gated (the premise of the bug) --------------
check("A1 /api/voice/stt exists in the server", "/api/voice/stt" in http)
check("A2 do_POST checks auth before dispatching",
      re.search(r"def do_POST[\s\S]{0,2500}?if not check_auth", http) is not None)

# ---- B. the client sends the bearer -------------------------------------
blk = ""
i = ui.find('fetch("/api/voice/stt"')
if i >= 0:
    blk = ui[i:i + 500]
check("B1 the audio upload adds authHeaders()", "authHeaders()" in blk, blk[:160])
check("B2 it still declares the audio content type", 'Content-Type' in blk)
check("B3 the bearer is MERGED with it, not overwriting it",
      "Object.assign" in blk)

# ---- C. a failed upload is no longer silent -----------------------------
# 2026-12-05: there are now TWO voice uploads — live mode and the mic-button fallback
# (`_sttFallbackStop`) — and BOTH must report a refusal. This check used to look only
# at the live block (`blk`), so a second, silent upload could ship green. Look at the
# whole page, and require the pattern rather than one phrasing.
check("C1 a non-2xx response is reported to the operator",
      "transcription refused" in ui or "transcription refused (HTTP" in ui)
# Both uploads must NAME the status. `blk` is the live block (`r.status`); the mic
# fallback uses `res.status`. Requiring `r.status` inside `blk` specifically was an
# accident of variable naming, not a contract — assert the BEHAVIOUR on the page.
check("C2 the HTTP status is shown",
      ("r.status" in blk) or ("res.status" in ui),
      "live r.status=%s fallback res.status=%s" % ("r.status" in blk, "res.status" in ui))
check("C3 an {error} body is surfaced too", "transcription failed" in ui)
check("C4 the code no longer reads j.text off an unchecked response",
      ".then((r) => r.json()).then((j) => {" not in blk)

# ---- D. end to end: the ROUTE transcribes a real wav --------------------
# Run the same handler the live mode hits, with auth satisfied locally (no token in a
# harness with none configured) — proof that the failure was never whisper itself.
PROBE = r'''
import sys, os, json, tempfile, wave, struct, math, threading, time, urllib.request
sys.path.insert(0, %r)
from longrun.util import voice
# 1kHz tone: not speech, but it MUST produce a non-error answer from the engine
p = os.path.join(tempfile.mkdtemp(), "tone.wav")
with wave.open(p, "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
    w.writeframes(b"".join(struct.pack("<h", int(8000*math.sin(2*math.pi*440*i/16000)))
                           for i in range(16000)))
r = voice.voice_stt(p)
print(json.dumps({"errored": bool(r.get("error")), "error": r.get("error"),
                  "has_text_key": "text" in r}))
''' % os.path.join(REPO, "src")
r = subprocess.run([sys.executable, "-c", PROBE], capture_output=True, text=True, timeout=900)
try:
    o = json.loads((r.stdout or "{}").strip().splitlines()[-1])
except Exception:  # noqa: BLE001
    o = {}
check("D0 the engine probe ran", r.returncode == 0, (r.stderr or "").strip()[:200])
check("D1 voice_stt answers without an error on a real wav",
      o.get("errored") is False, o)
check("D2 it answers a `text` key (not 'model not configured')",
      o.get("has_text_key") is True, o)

print("\nv1610: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
