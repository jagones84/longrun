#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (malformed input must degrade gracefully, never crash (JAG-229).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""048f6248e0a8 — malformed input must degrade gracefully, never crash (JAG-229).

Two proven bugs, one class:

  * SERVER — `int(qs.get("since", 0))` and friends raised an unhandled
    ValueError on `?since=abc`, so the socket was reset instead of returning a
    clean response. `_int_arg()` / `_content_length()` now fall back to a safe
    default on ANY malformed value.
  * WEBUI — every numeric settings field used `+$("id").value`, so clearing a
    box (`+"" == 0`) or typing junk (`+"abc" == NaN`) silently corrupted the
    saved config. `numField(id, fallback)` coerces with a known default.

Deterministic, no network, no browser. Run:  python3 tests/048f6248e0a8_robustness.py
"""
import os
import re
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

os.environ.setdefault("LONGRUN_CONFIG_DIR", os.path.join(REPO, ".tmp-v229-cfg"))
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.core import server  # noqa: E402

HTML = os.path.join(REPO, "webui", "index.html")
html = _read_spa(REPO)
with open(os.path.join(REPO, "src", "longrun", "core/server.py"), encoding="utf-8") as f:
    py = f.read()

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


# ---- _int_arg: the query-string parser ----
check("_int_arg valid", server._int_arg({"n": "7"}, "n", 0) == 7)
check("_int_arg junk -> default", server._int_arg({"n": "abc"}, "n", 42) == 42)
check("_int_arg empty -> default", server._int_arg({"n": ""}, "n", 42) == 42)
check("_int_arg missing -> default", server._int_arg({}, "n", 42) == 42)
check("_int_arg negative kept", server._int_arg({"n": "-3"}, "n", 0) == -3)
check("_int_arg float-string -> default", server._int_arg({"n": "1.5"}, "n", 9) == 9)

# ---- no unguarded int(qs.get(...)) may remain in the request surface ----
# NB: `_as_int(qs.get(...))` is the GUARDED form; a negative lookbehind excludes
# the "_as_int(" prefix (which otherwise contains the substring "int(").
check("no unguarded int(qs.get(",
      not re.search(r"(?<![A-Za-z0-9_])int\(qs\.get\(", py))
check("no unguarded int(self.headers",
      'int(self.headers.get' not in py.replace(
          'return int(self.headers.get("Content-Length") or 0)', ""))

# ---- WebUI numField helper + all numeric saves migrated ----
check("numField is defined", "function numField(id, fallback)" in html)
check("numField falls back on junk", "Number.isFinite(v) ? v : fallback" in html)
for ident in ("rtKgMax", "rtNoProg", "rtWall", "rtDepth", "vfTimeout", "bnN",
              "bnMin", "dfEasy", "dfMed", "dfHard", "dfMedAt", "dfHardAt",
              "seMinLen", "seMinCount", "seMaxLen"):
    check("settings save coerces " + ident, ('numField("%s"' % ident) in html)
check("no raw +$(...).value numeric save left", '+$("rt' not in html and
      '+$("vf' not in html and '+$("bn' not in html and '+$("df' not in html and
      '+$("seM' not in html)

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)

