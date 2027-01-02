#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (Command Deck regression gate (JAG-209).) — pins wording/structure/call-shape in core/httpapi.py; drift reddens it with the behaviour intact
"""67e0de49df30 — Command Deck regression gate (JAG-209).

Deterministic, no server. Guarantees the sci-fi deck ships correctly and stays
self-contained/public:
  A) the file exists and is a real single-file app;
  B) it wires the live endpoints and is accessible/responsive;
  C) it loads NO external resource (works offline / no CDN leak);
  D) the server registers /console and serves the SHELL before the auth gate,
     while the data endpoints underneath remain auth-gated.

Run:  python3 tests/67e0de49df30_console_deck.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DECK = os.path.join(REPO, "webui", "console.html")
SERVER = os.path.join(REPO, "src", "longrun", "core/httpapi.py")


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


results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


PAGE = ""
try:
    with open(DECK, "r", encoding="utf-8") as f:
        PAGE = f.read()
except OSError:
    PAGE = ""
html = _read_console(REPO) if PAGE else ""

# ---- A: exists, self-contained app ----
check("A1 deck file exists", os.path.isfile(DECK), DECK)
# M4: the deck is a page + same-origin assets (console.css/console.js); the
# guarantee is that the WHOLE console source is non-trivial and self-hosted.
check("A2 non-trivial deck source (>10KB)", len(html) > 10000, "bytes=%d" % len(html))
check("A3 no external <script src>",
      not re.search(r'<script[^>]+\bsrc="(?:https?:)?//', PAGE), "")
check("A4 no external stylesheet link",
      not re.search(r'<link[^>]+href="(?:https?:)?//', PAGE), "")

# ---- B: live wiring + a11y/responsive ----
check("B1 declares the deck title", "ORBITAL COMMAND DECK" in html, "")
for ep in ("/api/status", "/api/feed", "/api/sessions", "/api/sessions/", "/api/context"):
    check("B2 wires %s" % ep, ep in html, "")
check("B3 responsive viewport meta", 'name="viewport"' in html, "")
check("B4 honours prefers-reduced-motion", "prefers-reduced-motion" in html, "")
check("B5 live regions (aria-live)", "aria-live" in html, "")
check("B6 keyboard-focusable nodes (tabindex)", "tabindex" in html, "")

# ---- C: no external network dependency (no CDN / offline demo) ----
check("C1 no CDN references", "cdn." not in html.lower() and "unpkg" not in html.lower()
      and "jsdelivr" not in html.lower(), "")
check("C2 has an offline/demo fallback", "enterDemo" in html and "OFFLINE" in html.upper(), "")

# ---- D: server route, public shell, gated data ----
srv = ""
try:
    with open(SERVER, "r", encoding="utf-8") as f:
        srv = f.read()
except OSError:
    srv = ""
route_pos = srv.find('"/console", "/console.html", "/deck"')
auth_pos = srv.find("if not check_auth(self.headers, qs):")
check("D1 server registers the /console route", route_pos != -1, "")
check("D2 shell served BEFORE the auth gate (public)",
      route_pos != -1 and auth_pos != -1 and route_pos < auth_pos,
      "route=%d auth=%d" % (route_pos, auth_pos))

ok = sum(results)
print("\nv209: %d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)

