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

    check("A1 _sendEpoch is declared", re.search(r"^let _sendEpoch = 0;$", src, re.M) is not None)

    m = re.search(r"async function send\(text, display, atts\) \{.*?\n\}", src, re.S)
    check("A2 send() exists", m is not None)
    send = m.group(0) if m else ""
    check("A3 send() bumps the epoch", "_bumpSendEpoch()" in send)
    check("A4 the bump happens after the empty guard",
          send.index("if (!raw) return;") < send.index("_bumpSendEpoch()"))

    m2 = re.search(r"async function _sttFallbackStop\(\) \{.*?\n\}", src, re.S)
    check("B1 the whisper fallback exists", m2 is not None)
    fb = m2.group(0) if m2 else ""
    check("B2 the fallback snapshots the epoch before the await",
          re.search(r"const _ep = _sendEpoch;", fb) is not None)
    check("B3 the snapshot precedes the fetch",
          fb.index("const _ep = _sendEpoch;") < fb.index("await res.json()"))
    # 2026-12-05 (SECONDA segnalazione dell'operatore). Questo blocco pinnava il mio
    # PRIMO tentativo, che era SBAGLIATO: azzerava il prefisso (`base = _stale ? "" : ...`)
    # ma eseguiva comunque `inp.value = base + j.text`, e `j.text` E' la frase gia'
    # inviata — il box si riempiva lo stesso. La correzione vera e' un `return` PRIMA
    # della scrittura; `cd32ba9b183f_stt_send_race_behaviour.py` la pinna sul flusso.
    check("B4 the fallback compares the send epoch before writing",
          "if (_sendEpoch !== _ep) {" in fb)
    _stale_branch = fb.split("if (_sendEpoch !== _ep)")[-1].split("inp.value")[0]
    check("B5 the write is unreachable on a stale epoch (return)",
          "return;" in _stale_branch)
    check("B6 it still writes the fresh text", "inp.value = base + j.text;" in fb)

    check("C1 the browser recognizer re-baselines",
          "if (_recEpoch !== _sendEpoch) { base = \"\"; _recEpoch = _sendEpoch; return; }" in src)
    check("C2 the recognizer captures the epoch at start",
          "let _recEpoch = _sendEpoch;" in src)

    m3 = re.search(r"_rec.onresult = \(ev\) => \{.*?\n    \};", src, re.S)
    check("C3 onresult exists", m3 is not None)
    onres = m3.group(0) if m3 else ""
    check("C4 the epoch check runs BEFORE base is appended",
          onres.index("_recEpoch !== _sendEpoch") < onres.index("base += fin"))

    print()
    if _fails:
        print("9c7ebb92450e: %d FAILED - %s" % (len(_fails), ", ".join(_fails)))
        return 1
    print("9c7ebb92450e: all checks PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
