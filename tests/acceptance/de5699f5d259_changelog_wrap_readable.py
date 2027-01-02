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
    m = re.search(r"async function openChangelog\(\) \{.*?\n\}", src, re.S)
    check("A1 openChangelog exists", m is not None)
    cl = m.group(0) if m else ""

    # --- the commit SUBJECT wraps: never nowrap+ellipsis on the text -----------
    # 2026-12-05 (operator, screenshot): every line read `merge(evo): integrate mobile…`.
    check("B1 the old nowrap-on-the-whole-line is GONE",
          'li.style.cssText = "white-space:nowrap' not in cl,
          "that is what truncated every subject to one word")
    check("B2 the sha keeps nowrap (it is an id)",
          'sha.style.cssText = "flex:0 0 auto;color:var(--muted);white-space:nowrap"' in cl)
    check("B3 the subject wraps",
          "white-space:normal" in cl and "word-break:break-word" in cl)
    check("B4 the subject can actually use the width", "min-width:0" in cl)
    check("B5 the row is a flex pair (sha, subject)",
          "li.append(sha, subj)" in cl)
    check("B6 the date moved to the tooltip", "li.title =" in cl)

    # --- the release title: no doubled date, no bare (0) -----------------------
    check("C1 the doubled-date guard exists", "const _hasDate =" in cl)
    check("C2 the date is appended only when absent",
          "(rel.date && !_hasDate)" in cl)
    check("C3 an empty release says 'empty'", '"   ·  empty"' in cl)
    check("C4 the count is only printed when nonzero",
          '(_n ? "   (" + _n + ")" : "   ·  empty")' in cl)

    # --- the sections ARE expandable menus, stable first ----------------------
    check("D1 every release is a <details>", 'document.createElement("details")' in cl)
    check("D2 only the stable one starts open", "sec.open = isStable;" in cl)
    check("D3 the stable release is found", "const stable = rels.find" in cl)
    check("D4 collapsed sections show their count", '"   (" + _n' in cl)

    print()
    if _fails:
        print("de5699f5d259: %d FAILED - %s" % (len(_fails), ", ".join(_fails)))
        return 1
    print("de5699f5d259: all checks PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
