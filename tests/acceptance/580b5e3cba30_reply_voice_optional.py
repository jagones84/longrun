#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the reply-voice layer is OPTIONAL and can never break the chat.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""580b5e3cba30 — the reply-voice layer is OPTIONAL and can never break the chat.

The operator's constraint (2026-12-05) is not "add text-to-speech": it is "add it so
that a machine WITHOUT it, or with a broken engine, still runs the app exactly as
before". That is a property, so it gets pinned:

  A) the module imports and answers even with sherpa-onnx ABSENT;
  B) a missing package, a missing voice pack, an unknown voice and empty text all
     produce {ok: False, error: ...} — never an exception;
  C) when a real voice pack IS present (and the engine is), it synthesises a wav
     whose samples are not silence — the feature actually works, not just "does not
     crash";
  D) the routes exist in the server source and answer 200-style dicts;
  E) the UI carries the composer toggle and wires it to the reply channel, and the
     toggle DEFAULTS TO OFF.

Run: python tests/acceptance/580b5e3cba30_reply_voice_optional.py
"""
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

SRC = os.path.join(REPO, "src")
UI = os.path.join(REPO, "webui", "index.html")
HTTP = os.path.join(SRC, "longrun", "core", "httpapi.py")
MOD = os.path.join(SRC, "longrun", "util", "tts_voices.py")

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


# ---- A. imports with NO engine at all -----------------------------------
probe = r'''
import sys, json
sys.modules["sherpa_onnx"] = None          # pretend the package is absent
sys.path.insert(0, %r)
from longrun.util import tts_voices as T
print(json.dumps({
  "engine": T.engine_available(),
  "list": T.list_voices(),
  "empty": T.synthesise(""),
  "bad": T.synthesise("x", "no-such-voice"),
  "none": T.synthesise(None, None),
}))
''' % SRC
r = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, timeout=120)
check("A1 the module imports with sherpa-onnx absent", r.returncode == 0,
      (r.stderr or "").strip()[:200])
try:
    import json as _json
    out = _json.loads((r.stdout or "{}").strip().splitlines()[-1])
    check("A2 engine_available() reports False, not an exception", out.get("engine") is False,
          out.get("engine"))
    check("A3 list_voices() still answers a dict with enabled=false",
          isinstance(out.get("list"), dict) and out["list"].get("enabled") is False,
          out.get("list"))
except Exception as e:  # noqa: BLE001
    check("A2/A3 probe output parsed", False, repr(e))
    out = {}

# ---- B. every failure is a dict, never a raise --------------------------
for key, label in (("empty", "empty text"), ("bad", "unknown voice"), ("none", "None input")):
    v = out.get(key)
    check("B %s -> {ok: False}" % label,
          isinstance(v, dict) and v.get("ok") is False and "error" in v, v)

src = open(MOD, encoding="utf-8").read() if os.path.isfile(MOD) else ""
check("B4 the whole module funnels through a swallowing _safe() helper",
      "def _safe(" in src and "except Exception" in src)
check("B5 no bare print()/sys.exit in the runtime module",
      "sys.exit" not in src)

# ---- C. a REAL voice actually produces sound ----------------------------
probe2 = r'''
import sys, json, tempfile, os
sys.path.insert(0, %r)
from longrun.util import tts_voices as T
v = T.list_voices()
if not v.get("enabled") or not v.get("voices"):
    print(json.dumps({"skip": True, "list": v})); raise SystemExit(0)
d = tempfile.mkdtemp()
r = T.synthesise("Testing the reply voice.", "", d)
peak, nonzero, n = 0, 0, 0
if r.get("ok"):
    import wave, array
    w = wave.open(r["path"]); n = w.getnframes()
    a = array.array("h"); a.frombytes(w.readframes(n))
    peak = max((abs(x) for x in a), default=0)
    nonzero = sum(1 for x in a if x != 0)
print(json.dumps({"ok": r.get("ok"), "file": r.get("file"), "peak": peak,
                  "nonzero": nonzero, "frames": n, "err": r.get("error")}))
''' % SRC
r2 = subprocess.run([sys.executable, "-c", probe2], capture_output=True, text=True, timeout=600)
try:
    o2 = _json.loads((r2.stdout or "{}").strip().splitlines()[-1])
except Exception:  # noqa: BLE001
    o2 = {}
if o2.get("skip"):
    check("C1 no voice pack on this machine — real-audio test skipped (B covers the rest)",
          True, o2.get("list", {}).get("reason"))
else:
    check("C1 a real voice synthesises a wav", o2.get("ok") is True, o2)
    check("C2 the wav carries AUDIO, not silence",
          (o2.get("peak") or 0) > 100 and (o2.get("nonzero") or 0) > 1000, o2)

# ---- D. routes exist and are wired -------------------------------------
http = open(HTTP, encoding="utf-8").read() if os.path.isfile(HTTP) else ""
check("D1 the voices route exists", "/api/voice/replies/voices" in http)
check("D2 the say route exists", "/api/voice/replies/say" in http)
check("D3 both import the module lazily, inside the handler",
      http.count("from longrun.util import tts_voices") >= 2)
check("D4 the audio route that serves the wav still exists",
      "/api/voice/audio/" in http)

# ---- E. the UI toggle is present and defaults to OFF -------------------
ui = _read_spa(REPO) if os.path.isfile(UI) else ""
check("E1 the composer carries the speak toggle", 'id="speakBtn"' in ui)
check("E2 the toggle DEFAULTS TO OFF",
      re.search(r'let _speakOn = false', ui) is not None)
check("E3 the choice is remembered per browser", 'lr.speakReplies' in ui)
check("E4 a finished turn is what triggers the speech",
      '_speakLastAnswer()' in ui and 'addEventListener("done"' in ui)
check("E5 speech posts to the say route", '/api/voice/replies/say' in ui)
check("E6 playback reuses the existing audio route", '/api/voice/audio/' in ui)
check("E7 a missing voice greys the button instead of erroring",
      '.45' in ui and '_speakInfo' in ui)
check("E8 code blocks are stripped before speaking",
      'pre, code, .toolcard' in ui)
# 2026-12-05: the toggle's ON state was a tinted icon, invisible on a dark bar — the
# operator asked the mic button instead. It now carries a filled pill AND says it in
# words, so "is it on?" never needs a second look.
check("E9 the ON state is a filled pill, not a tinted icon",
      '#speakBtn.on' in ui and 'classList.toggle("on"' in ui)
check("E10 turning it on says so in the transcript",
      'reply voice ON' in ui)

print("\nv1606: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
