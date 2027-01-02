# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (index.html plus the extracted assets as one source string...) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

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

HTML = os.path.join(ROOT, "webui", "index.html")

_fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" - " + detail) if detail else ""))
    if not ok:
        _fails.append(name)


def main():
    src = _read_spa(ROOT)

    # --- the ONE abort door exists and closes all THREE capture paths ----------
    m = re.search(r"function _abortDictation\(\) \{.*?\n\}", src, re.S)
    check("A1 _abortDictation exists", m is not None)
    ab = m.group(0) if m else ""
    check("A2 it stops the browser recognizer",
          "_recSilenceStop()" in ab and "_rec.abort()" in ab)
    check("A3 it detaches the recognizer callbacks",
          "_rec.onresult = null" in ab,
          "a pending onresult after abort() would still write the box")
    check("A4 it clears the recognizer state",
          "_rec = null" in ab and "_recOn = false" in ab)
    check("A5 it stops the whisper CAPTURE (not the transcription)",
          "_sttFallbackStopCapture()" in ab)
    check("A6 it does NOT call the full stop (which POSTs the audio)",
          "_sttFallbackStop();" not in ab,
          "that would transcribe the audio of an already-sent message")
    check("A7 it stops live voice mode",
          "_liveStop()" in ab)

    # --- send() calls it, at the right moment ----------------------------------
    m2 = re.search(r"async function send\(text, display, atts\) \{.*?\n\}", src, re.S)
    check("B1 send() exists", m2 is not None)
    snd = m2.group(0) if m2 else ""
    check("B2 send() calls _abortDictation", "_abortDictation();" in snd)
    check("B3 the abort happens with the epoch bump (same decision point)",
          snd.index("_bumpSendEpoch()") < snd.index("_abortDictation();"))
    check("B4 it runs before the box is cleared",
          snd.index("_abortDictation();") < snd.index("inp.value = \"\""))

    # --- the capture-only teardown is real -------------------------------------
    m3 = re.search(r"function _sttFallbackStopCapture\(\) \{.*?\n\}", src, re.S)
    check("C1 _sttFallbackStopCapture exists", m3 is not None)
    cap = m3.group(0) if m3 else ""
    check("C2 it clears the recorder state", "_sttRec = null" in cap)
    check("C3 it stops the tracks", "getTracks().forEach" in cap)
    check("C4 it does NOT touch inp.value", "inp.value" not in cap)
    check("C5 it does NOT fetch", "fetch" not in cap)
    check("C6 the full stop composes it", "_sttFallbackStopCapture();" in
          re.search(r"async function _sttFallbackStop\(\) \{.*?\n\}", src, re.S).group(0))

    print()
    if _fails:
        print("180afc5dbec6: %d FAILED - %s" % (len(_fails), ", ".join(_fails)))
        return 1
    print("180afc5dbec6: all checks PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
