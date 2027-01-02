#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the chat header follows the SESSION SWITCH, not only a rail load.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""5b8a3d1c7e42 — the chat header follows the SESSION SWITCH, not only a rail load.

Operator (mobile, 2026-12-16): "in mobile mode the chat name at the top left does not
update when I change chat". `#chatHead` (and the collapsed-panel `#sessBadge`) were
repainted ONLY by `loadSessions()`, which the 5c53829f local-paint optimisation removed
from `selectSession()` — so a switch updated the transcript and left the previous
session's name above it.

Contract locked here, on the BODY of `selectSession` (brace-matched, not a slice to a
neighbouring declaration):
  * it repaints the header (`renderChatHead()`) on the switch;
  * it repaints the collapsed-panel badge (`updateSessBadge()`), whose text comes from
    `_activeTitle` — so the switch also points `_setActiveTitle` at the new chat, and
    the three calls land in that order;
  * the switch still does NOT refetch the rail (`loadSessions` stays out of the body) —
    the repaint reads the titles already cached from the last `/api/sessions` payload.
Source-lock, deterministic, offline.
Run: python3 tests/acceptance/5b8a3d1c7e42_chathead_switch_refresh.py
"""
import os
import re

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read_spa(_root):
    import io as _io
    with _io.open(os.path.join(_root, "webui", "index.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    _refs = re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html)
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


def _fn(src, name):
    """Body of `function name(...) {...}` by brace matching (nested braces included)."""
    m = re.search(r"function\s+" + re.escape(name) + r"\s*\([^)]*\)\s*\{", src)
    if not m:
        return ""
    i = m.end() - 1
    depth = 0
    for j in range(i, len(src)):
        if src[j] == "{":
            depth += 1
        elif src[j] == "}":
            depth -= 1
            if depth == 0:
                return src[i:j + 1]
    return ""


HTML = _read_spa(REPO)
JS = _fn(HTML, "selectSession")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


i_set = JS.find("setSessionId(s.id)")
i_title = JS.find("_setActiveTitle(")
i_head = JS.find("renderChatHead();")
i_badge = JS.find("updateSessBadge();")

check("A1 the switch repaints the chat header", i_head > 0, i_head)
check("A2 the repaint happens AFTER the id changes and BEFORE the badge",
      i_set > 0 and i_set < i_title < i_head < i_badge, (i_set, i_title, i_head, i_badge))
check("A3 the badge title comes from the cached payload, never a refetch",
      "_sessTitle[s.id]" in JS and "loadSessions" not in JS, "")
check("A4 the title slot is exported and declared in the SPA sources",
      "function _setActiveTitle(" in HTML and "_sessTitle" in HTML, "")

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
raise SystemExit(0 if all(RESULTS) else 1)
