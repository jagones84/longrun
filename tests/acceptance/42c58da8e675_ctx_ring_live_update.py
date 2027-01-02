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

    m = re.search(r"function _setCmpRing\(pct\) \{.*?\n\}", src, re.S)
    check("A1 _setCmpRing exists", m is not None)
    ring = m.group(0) if m else ""

    m2 = re.search(r"async function loadCtx\(\) \{.*?\n\}", src, re.S)
    check("A2 loadCtx exists", m2 is not None)
    loadctx = m2.group(0) if m2 else ""

    check("A3 the guard keeps the rounded percentage",
          "_cmpRing = shown" in ring and "const shown = Math.round(p)" in ring)
    check("A4 the guard compares BOTH number and band",
          re.search(r"_cmpRing === shown && _cmpRingLvl === lvl", ring) is not None)
    check("A5 the old band-only guard is GONE",
          "_cmpRing === lvl" not in ring,
          "band-only compare leaves the ring frozen below 50%")
    check("A6 the colour band is still tracked", "_cmpRingLvl = lvl" in ring)

    # The reset path sets `el.innerHTML = ""` BEFORE the guard, so the pin must look at
    # the PAINT (the rindex), not at the first occurrence of the property.
    check("B1 an unchanged value returns before the ring is painted",
          ring.index("if (_cmpRing === shown") < ring.rindex("el.innerHTML"))
    check("B2 the reset path clears BOTH trackers",
          "_cmpRing = null" in ring and "_cmpRingLvl = null" in ring)

    check("E1 loadCtx calls _repaintCtx()", "_repaintCtx();" in loadctx,
          "without it the left ring only follows loadSessions()")
    check("E2 loadCtx no longer calls _setCmpRing directly",
          "_setCmpRing(pct)" not in loadctx)
    m3 = re.search(r"function _repaintCtx\(\) \{.*?\n\}", src, re.S)
    check("E3 _repaintCtx exists", m3 is not None)
    rep = m3.group(0) if m3 else ""
    check("E4 _repaintCtx paints the composer ring", "_setCmpRing(_ctxPct)" in rep)
    check("E5 _repaintCtx paints the active rail row", "sess-ctx" in rep)
    # 2bd592de repainted EVERY rail copy: the singular `if (_row &&` guard became
    # a plural emptiness guard. Assert the SEMANTICS, not the old spelling: the
    # paint (`_pill.outerHTML`) must sit INSIDE the `_rows.length` guard (an empty
    # NodeList is never painted) and behind the per-row pill guard.
    _guard = rep.find("if (_rows.length")
    _paint = rep.find("_pill.outerHTML")
    check("E6 _repaintCtx guards a missing row",
          _guard != -1 and _paint > _guard
          and "if (_pill)" in rep and rep.index("if (_pill)") < _paint
          and "_rows.forEach" in rep and rep.index("_rows.forEach") > _guard)

    check("F1 a context poll exists",
          re.search(r"setInterval\(_ctxPollTick, 15000\)", src) is not None)
    m4 = re.search(r"function _ctxPollTick\(\) \{.*?\n\}", src, re.S)
    check("F2 the poll skips a hidden tab", m4 is not None and "document.hidden" in m4.group(0))
    check("F3 the poll needs a session", m4 is not None and "sessionId" in m4.group(0))
    check("F4 it polls the ONE door (loadCtx)", m4 is not None and "loadCtx()" in m4.group(0))
    check("F5 returning to the tab polls immediately",
          re.search(r'if \(!document\.hidden\) _ctxPollTick\(\);', src) is not None)

    print()
    if _fails:
        print("42c58da8e675: %d FAILED - %s" % (len(_fails), ", ".join(_fails)))
        return 1
    print("42c58da8e675: all checks PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
