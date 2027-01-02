#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (three small verified bugs, three areas.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""1f90dadee5b6 — three small verified bugs, three areas.

W1 composer chips: the #cmdChips div carries inline `display:flex`, which beats
   the `hidden` attribute — the empty bar is ALWAYS visible (dead strip above
   the input). The function must drive visibility via style.display instead.
W2 stale chips: `loadSkills()` fills _skillsCache async but never re-renders
   the chips — a /skill typed before the cache loads stays grey until the next
   keystroke.
B3 dropped thought: the OpenAI-envelope branch of `normalize_action`
   (`{"name","arguments"}`) returns only action/tool/args — the model's
   `thought` is lost and the CoT attribution breaks for those models.

Deterministic: statics on webui/index.html + one unit on agent.py.
"""
import os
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

sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


HTML = _read_spa(REPO)

_div = HTML[HTML.find('<div id="cmdChips"'):HTML.find('<div id="cmdChips"') + 200]
check("W1 chips visibility is driven by JS, not fought by inline CSS",
      "display:flex" not in _div and "display: flex" not in _div, _div[:150])
_fn = HTML[HTML.find("function _renderCmdChips()"):]
_fn = _fn[:_fn.find("}\n", _fn.find("box.hidden"))]
check("W1b the function toggles display itself",
      "style.display" in _fn, "toggle present")
_ls = HTML[HTML.find("async function loadSkills()"):]
_ls = _ls[:_ls.find("}\n", _ls.find("renderSkills();")) + 2]
check("W2 skill cache fill re-renders the composer chips",
      "_renderCmdChips()" in _ls, "re-render on load")

from longrun.core import server as _srv  # noqa: E402,F401 — first: breaks the agent<->server cycle
from longrun.agent import agent as _ag  # noqa: E402

n = _ag.normalize_action({"name": "fs.read", "arguments": {"path": "a.py"},
                           "thought": "read the file"})
check("B3 OpenAI envelope keeps the thought",
      isinstance(n, dict) and n.get("thought") == "read the file"
      and n.get("tool") == "fs.read", n)

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
