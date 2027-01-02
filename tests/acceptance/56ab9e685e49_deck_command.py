#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (Command Deck interactive console regression gate (JAG-210).) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""56ab9e685e49 — Command Deck interactive console regression gate (JAG-210).

Deterministic, no server. Guarantees the deck is a real *app* (not just a
dashboard): it can transmit a directive to the live harness and stream the
reply, with an abort path and a demo fallback.

  A) the Command Console UI exists (input / send / abort / output);
  B) it is wired to the live streaming contract (/api/chat/stream + abort);
  C) it consumes the SSE events the server actually emits;
  D) it stays self-contained (no external resource) and accessible;
  E) keyboard control (Enter=send, Esc=abort) and /goal support.

Run:  python3 tests/56ab9e685e49_deck_command.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DECK = os.path.join(REPO, "webui", "console.html")
results = []


def _read_console(_root):
    """console.html plus its extracted assets as one source string (M4)."""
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


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


try:
    open(DECK, "r", encoding="utf-8").close()
    html = _read_console(REPO)
except OSError:
    html = ""

# ---- A: the console UI exists ----
for el in ('id="cmdInput"', 'id="cmdSend"', 'id="cmdAbort"', 'id="cmdOut"'):
    check("A1 has %s" % el, el in html, "")
check("A2 console panel labelled", 'aria-labelledby="h-cmd"' in html, "")
check("A3 output is a live log region", 'id="cmdOut"' in html and 'role="log"' in html
      and "aria-live" in html, "")

# ---- B: wired to the live streaming contract ----
check("B1 posts to /api/chat/stream", "/api/chat/stream" in html, "")
check("B2 can abort (/api/chat/abort)", "/api/chat/abort" in html, "")
check("B3 uses EventSource (SSE)", "new EventSource(" in html, "")
check("B4 transmit() actually opens the stream", "function transmit()" in html
      and "EventSource(url)" in html, "")
check("B5 abort is POSTed", '.catch' in html and "abort transmitted" in html, "")

# ---- C: consumes the real SSE events ----
for ev in ("chat.run", "chat.delta", "chat.done", '"done"', '"error"', "tool.call", "tool.result"):
    check("C1 handles event %s" % ev, ev in html, "")
check("C2 appends streamed text", "cmdDelta(" in html and "textContent += text" in html, "")

# ---- D: self-contained + accessible ----
check("D1 no external <script src>",
      not re.search(r'<script[^>]+\bsrc="(?:https?:)?//', html), "")
check("D2 no CDN references", not any(x in html.lower() for x in ("cdn.", "unpkg", "jsdelivr")), "")
check("D3 has a demo fallback (file:// / offline)", "demoTransmit" in html and "state.offline" in html, "")
check("D4 disables send while streaming", 'disabled = run' in html, "")

# ---- E: keyboard + /goal ----
check("E1 Enter sends", 'e.key === "Enter"' in html, "")
check("E2 Escape aborts", 'e.key === "Escape"' in html, "")
check("E3 /goal autonomous mode", "/^\\/goal\\b/i" in html and "mode=goal" in html, "")
check("E4 wired at startup", "wireConsole()" in html, "")

ok = sum(results)
print("\nv210: %d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)

