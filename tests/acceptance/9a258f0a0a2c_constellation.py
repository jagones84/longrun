#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (Orbit constellation: aggregate endpoint + non-modal window + deep-link (JAG-296).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""9a258f0a0a2c — Orbit constellation: aggregate endpoint + non-modal window + deep-link (JAG-296).

Locked here:
  * `longrun.orbit.api._constellation()` aggregates agents + jobs + every agent's graph;
  * `GET /api/orbit/constellation` is registered;
  * the Orbit deck has ONE floating, NON-modal window (no backdrop), an AGENT/ALL
    scope menu, clusters per agent, and builds deep-links with session+node;
  * the main WebUI honours `?session=` and `?node=`.

Deterministic, no live model. Run: python3 tests/9a258f0a0a2c_constellation.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read_deck(_root):
    """orbit.html plus the extracted assets as one source string...

    Same contract as _read_spa() for index.html (M4): the asset list is parsed
    from orbit.html itself (the /assets/orbit/ <link> stylesheet and the
    ordered module tags), wrapped in <style>/<script> tags so the text mirrors
    the pre-split inline layout."""
    import io as _io
    import re as _re
    with _io.open(os.path.join(_root, "src", "longrun", "orbit", "web", "orbit.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    _refs = _re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html)
    for _rel in _refs:
        if not _rel.startswith("/assets/orbit/"):
            continue
        _p = os.path.join(_root, "webui", _rel.lstrip("/"))
        if os.path.exists(_p):
            with _io.open(_p, encoding="utf-8") as _f:
                _c = _f.read()
            _wrap = "script" if _rel.endswith(".js") else "style"
            _parts.append("<%s>\n%s</%s>" % (_wrap, _c, _wrap))
    return "\n".join(_parts)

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

sys.path.insert(0, os.path.join(REPO, "src"))
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


from longrun.orbit import api as oapi  # noqa: E402

check("api exposes _constellation", hasattr(oapi, "_constellation"))
c = oapi._constellation()
check("constellation shape", set(["agents", "jobs", "graphs"]) <= set(c.keys()))
check("agents is a list", isinstance(c["agents"], list))
check("jobs is a list", isinstance(c["jobs"], list))
check("graphs is a dict", isinstance(c["graphs"], dict))

with open(os.path.join(REPO, "src", "longrun", "orbit", "api.py"), encoding="utf-8") as f:
    a = f.read()
check("constellation route registered", '"/api/orbit/constellation"' in a)

ui = _read_deck(REPO)
check("constellation DOCKED panel exists",
      'id="constPanel"' in ui and 'id="constSvg"' in ui and 'id="constBody"' in ui)
check("the constellation is NOT a floating window", ".cwin" not in ui)
check("NO modal backdrop / old modal gone",
      'class="modal"' not in ui and "tacModal" not in ui)
check("page grid reorganized (AGENTS|JOB, ORG|CONSTELLATION, ROUTINES|FEED)",
      "grid2 ab" in ui and "grid2 oc" in ui and "grid2 rf" in ui)
check("AGENT/ALL is ONE scope menu (2026-11-09)", 'id="constMode"' in ui
      and 'value="all"' in ui and 'id="constAgent"' not in ui)
check("clusters per agent", "byAgent" in ui)
check("directed arrows (markers)", "mJob" in ui and "marker-end" in ui)
check("deep-link carries session+node", "session=" in ui and "node=" in ui)

gui = _read_spa(REPO)
check("main reads ?session param", 'searchParams.get("session")' in gui)
check("main reads ?node param", 'searchParams.get("node")' in gui)

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)

