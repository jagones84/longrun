#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (round-2 bug fixes (JAG-299).) — pins wording/structure/call-shape in core/events.py, core/httpapi.py, core/server.py; drift reddens it with the behaviour intact
"""9ea50d885c3f — round-2 bug fixes (JAG-299).

Locked here:
  * server.py: a chat turn only clears ITS OWN `_ACTIVE_CHAT` registration (a
    token), so two overlapping requests on one session no longer have the first
    turn's exit mark the second as inactive (broke /api/chat/live + attach);
  * console.html: `endTurn` clears the demo typing interval, so Abort in demo mode
    actually stops the fake streaming;
  * editor.js: read/write/raw are scoped to the session workspace (the tree always
    was; these calls were not).

Deterministic, no live model. Run: python3 tests/9ea50d885c3f_round2.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read_console(_root):
    """console.html plus its extracted assets as one source string (M4).

    Same contract as _read_deck(): console.css + console.js, wrapped in
    <style>/<script> tags so the text mirrors the pre-split inline layout."""
    import io as _io
    import re as _re
    with _io.open(os.path.join(_root, "webui", "console.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    _refs = _re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html)
    for _rel in _refs:
        if not _rel.startswith("/assets/console"):
            continue
        _p = os.path.join(_root, "webui", _rel.lstrip("/"))
        if os.path.exists(_p):
            with _io.open(_p, encoding="utf-8") as _f:
                _c = _f.read()
            _wrap = "script" if _rel.endswith(".js") else "style"
            _parts.append("<%s>\n%s</%s>" % (_wrap, _c, _wrap))
    return "\n".join(_parts)
sys.path.insert(0, os.path.join(REPO, "src"))
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


# ---------------------------------------------------------------- server.py
# The turn bracket lives in `core/events.py` (turn_begin/turn_end): the streaming,
# the synchronous and the in-process MCP paths all end a turn there, so the active
# registry moved with it. Read all three modules — the INVARIANT is what matters
# ("only the owning turn clears"), not which file happens to hold the line.
s = (read("src", "longrun", "core/server.py")
     + read("src", "longrun", "core/httpapi.py")
     + read("src", "longrun", "core/events.py"))
check("turn registration carries a unique token",
      '"tok": _turn_tok' in s or '"tok": tok' in s)
check("only the owning turn clears its registration",
      'if tok is None or (cur or {}).get("tok") is tok:' in s)
ev = read("src", "longrun", "core/events.py")
st = read("src", "longrun", "memory", "stores.py")
check("the persistence layer no longer pops the active registry (owner-only)",
      "_ACTIVE_CHAT.pop(" not in st)
check("the owner keeps both pops (guarded turn bracket + forget path)",
      # 2026-12-13: THREE pops now — the Dec-12 liveness fix added the sweep
      # reaper (idle-window OR hard-ceiling eviction with a `why`). The turn
      # bracket stays token-guarded (`is tok`) and the forget path stays a
      # deliberate clear; the reaper only takes registrations NEITHER bound
      # still covers. Count 3, and each site keeps its guard.
      ev.count("_ACTIVE_CHAT.pop(") == 3
      and 'if tok is None or (cur or {}).get("tok") is tok:' in ev
      and '"why": "idle" if idle else "hard"' in ev)

# -------------------------------------------------------------- console.html
c = _read_console(REPO)
check("endTurn clears the demo typing interval",
      "if (demoTyping){ clearInterval(demoTyping); demoTyping = null; }" in c)

# ---------------------------------------------------------------- editor.js
e = read("webui", "assets", "editor.js")
check("editor fs calls are session-scoped", e.count("sessionQS()") >= 3)
check("editor write passes the session", "content: t.value, session: SESSION()" in e)
check("editor read/raw use sessionQS",
      "jget(\"/api/fs/read?path=\" + encodeURIComponent(path) + sessionQS())" in e
      and "/api/fs/raw?path=\" + encodeURIComponent(t.path)" in e)

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)

