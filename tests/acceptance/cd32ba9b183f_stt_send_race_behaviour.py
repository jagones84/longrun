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


def body_of(src, name, kind="async function"):
    m = re.search(re.escape(kind + " " + name) + r"\([^)]*\) \{.*?\n\}", src, re.S)
    return m.group(0) if m else ""


def main():
    src = _read_spa(ROOT)

    # The DEFECT, restated so the pin cannot drift: a Send during transcription
    # empties the box, and the transcription callback wrote the text back. My first
    # fix only zeroed the PREFIX and still wrote `j.text` -- the box refilled anyway.
    # 2026-12-05, operator: "rimane riempita dal messaggio se sono abbastanza veloce".
    ex = body_of(src, "_sttFallbackStop")
    check("A1 the whisper fallback exists", bool(ex))
    check("A2 it compares the send epoch", "_sendEpoch !== _ep" in ex)

    # THE behavioural pin: on a stale epoch the write to `inp.value` must be
    # UNREACHABLE, not merely different. Find the guard and the assignment.
    m = re.search(r"if \(_sendEpoch !== _ep\) \{(.*?)\n      \}", ex, re.S)
    check("A3 the stale branch is a block", m is not None)
    guard = m.group(1) if m else ""
    check("A4 the stale branch RETURNS", "return;" in guard,
          "without it the assignment below still runs")
    check("A5 the stale branch writes nothing", "inp.value" not in guard)
    check("A6 it TELLS the operator instead of vanishing silently",
          "discarded" in guard)

    # Everything after the guard is the fresh path.
    after = ex.split("if (_sendEpoch !== _ep)")[-1]
    check("A7 the write happens after the guard",
          after.index("return;") < after.index("inp.value = base + j.text"))

    # The recognizer path: same rule, checked at the TOP of onresult.
    check("B1 the recognizer compares the epoch",
          "if (_recEpoch !== _sendEpoch) { base = \"\"; _recEpoch = _sendEpoch; return; }" in src)
    m2 = re.search(r"_rec.onresult = \(ev\) => \{.*?\n    \};", src, re.S)
    check("B2 onresult exists", m2 is not None)
    onres = m2.group(0) if m2 else ""
    # Strip `//` comments FIRST: the guard's own explanatory comment names
    # `inp.value` in prose, and a pin that reads comments measures the documentation
    # instead of the code — it reported the fix as missing while the fix was correct.
    code = re.sub(r"//[^\n]*", "", onres)
    check("B3 the stale branch returns BEFORE any write",
          code.index("_recEpoch !== _sendEpoch") < code.index("inp.value"))
    check("B4 and before accumulating",
          onres.index("_recEpoch !== _sendEpoch") < onres.index("base += fin"))

    # `send()` must still bump the epoch, or neither guard can ever fire.
    snd = body_of(src, "send")
    check("C1 send() bumps the epoch", "_bumpSendEpoch()" in snd)
    check("C2 the bump is after the empty guard",
          snd.index("if (!raw) return;") < snd.index("_bumpSendEpoch()"))

    print()
    if _fails:
        print("cd32ba9b183f: %d FAILED - %s" % (len(_fails), ", ".join(_fails)))
        return 1
    print("cd32ba9b183f: all checks PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
