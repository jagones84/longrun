#!/usr/bin/env python3
"""5b8a3d1c7e42 — the chat header follows the SESSION SWITCH, not only a rail load.

Operator (mobile, 2026-12-16): "in mobile mode the chat name at the top left does not
update when I change chat". `#chatHead` (and the collapsed-panel `#sessBadge`) were
repainted ONLY by `loadSessions()`, which the 5c53829f local-paint optimisation removed
from `selectSession()` — so a switch updated the transcript and left the previous
session's name above it.

Contract locked here:
  * `selectSession` repaints the header (`renderChatHead()`) on the switch;
  * it repaints the collapsed-panel badge too (`updateSessBadge()`), whose text comes
    from `_activeTitle` — so the switch also points `_setActiveTitle` at the new chat;
  * the switch still does NOT refetch the rail (`loadSessions();` stays out) — the
    repaint reads the titles already cached from the last `/api/sessions` payload.
Source-lock, deterministic, offline.
Run: python3 tests/acceptance/5b8a3d1c7e42_chathead_switch_refresh.py
"""
import os

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read_spa(_root):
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


HTML = _read_spa(REPO)
JS = HTML[HTML.index("function selectSession("):HTML.index("let _agents = {};")]
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


i_set = JS.find("setSessionId(s.id)")
i_head = JS.find("renderChatHead();")

check("A1 the switch repaints the chat header",
      "function selectSession(" in JS and i_head > 0, i_head)
check("A2 the repaint happens AFTER the id changes",
      i_set > 0 and i_head > i_set, (i_set, i_head))
check("A3 the collapsed-panel badge follows the switch too",
      "updateSessBadge();" in JS and "_setActiveTitle(" in JS, "")
check("A4 the badge title comes from the cached sessions payload, no refetch",
      "loadSessions();" not in JS, "")

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
raise SystemExit(0 if all(RESULTS) else 1)
