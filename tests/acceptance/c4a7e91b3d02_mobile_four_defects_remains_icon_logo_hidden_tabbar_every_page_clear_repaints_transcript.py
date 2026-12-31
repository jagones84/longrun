#!/usr/bin/env python3
"""c4a7e91b3d02 — the operator's four mobile WebUI defects (screenshot, 2026-12-30).

Operator, verbatim (one message, four complaints):
  (1) the 'remains loop: on/off' TEXT pill in the top bar must be an ICON like its
      neighbours, with a mouse-over tooltip that names it;
  (2) on mobile the Longrun LOGO in the top bar must disappear (it eats top-bar space);
  (3) in mobile mode the 'sessions' bottom tab does not work and does not show sessions
      when you are NOT inside a chat thread (after 'Reset all chats', or while the
      Control/Artifacts/Market page is up);
  (4) after the operator's 'Reset all chats and yours' the OLD chat threads remained in
      the chat pane — only the rail refreshed.

Measured causes (the live code, before this change):
  (1) `_paintRemainsPill` wrote `el.textContent = "remains loop: on|off"`, so the pill
      carried a sentence instead of a mark; its neighbours are 17 px stroke-1.8 SVGs.
  (2) the phone tiers only did `#topbar .logo { font-size: 0 }` — the wordmark was
      shrunk to a 20 px mark and still occupied the bar; the landscape phone rail did
      the same at 20 px.
  (3) `#tabbar` lived INSIDE `#app` (index.html, the last child of the chat column),
      and the three top-level pages keep `#app` out of reach — `inert` while Control is
      up (23-layout-boot.js showControl), `display:none` for Artifacts and Market — so
      the bar was either unreachable or not rendered at all. And after a reset-all
      (`sessionId` null) the rail's first-run open list is seeded from the active
      session's group, so every group was rendered COLLAPSED and the drawer read empty.
  (4) the feed's `session.cleared` listener wiped #log + the chat tree ONLY when
      `d.session === sessionId`, and the replay table entry
      (`"session.cleared": () => { loadSessions(); if (sessionId) loadHistory(); }`)
      never wiped at all and did NOTHING when no session was active — `loadHistory()`
      returns at its first line for a falsy sessionId, so the old thread stayed painted.

Deterministic: source contracts + the REAL shipped JS driven under node (no browser, no
server, no model).
Run: python3 tests/acceptance/c4a7e91b3d02_mobile_four_defects_remains_icon_logo_hidden_tabbar_every_page_clear_repaints_transcript.py
"""
import json
import os
import re
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
R = []


def check(name, ok, detail=""):
    R.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


INDEX = read("webui", "index.html")
CSS = read("webui", "assets", "app.css")
FEED = read("webui", "assets", "app", "15-feed.js")
APPR = read("webui", "assets", "app", "14-models-approvals.js")
SESS = read("webui", "assets", "app", "09-sessions.js")


def _strip_js(src):
    """Blank out JS strings/comments, preserving LENGTH (indices stay valid)."""
    out, i, n = list(src), 0, len(src)
    while i < n:
        c = src[i]
        if c in ('"', "'", "`"):
            q = c
            i += 1
            while i < n and src[i] != q:
                if src[i] == "\\":
                    out[i] = " "
                    i += 1
                    if i < n:
                        out[i] = " "
                        i += 1
                    continue
                out[i] = " "
                i += 1
            i += 1
            continue
        if c == "/" and i + 1 < n and src[i + 1] == "/":
            while i < n and src[i] != "\n":
                out[i] = " "
                i += 1
            continue
        if c == "/" and i + 1 < n and src[i + 1] == "*":
            while i < n and not (src[i] == "*" and i + 1 < n and src[i + 1] == "/"):
                out[i] = " "
                i += 1
            i += 2
            continue
        i += 1
    return "".join(out)


def fn(src, name):
    """Body of `function NAME(...) { ... }`, brace-counted on stripped source."""
    m = re.search(r"(?:async\s+)?function\s*\*?\s+" + re.escape(name)
                  + r"\s*\([^)]*\)\s*\{", src)
    if not m:
        return ""
    clean, i = _strip_js(src), m.end() - 1
    dep = 0
    for j in range(i, len(clean)):
        dep += (clean[j] == "{") - (clean[j] == "}")
        if dep == 0 and j > i:
            return src[i:j + 1]
    return ""


def node(js):
    """Run JS under node, return (ok, parsed-json-or-stdout)."""
    try:
        r = subprocess.run(["node", "-e", js], capture_output=True, text=True,
                           timeout=30)
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)
    if r.returncode != 0:
        return False, (r.stderr or r.stdout)[-300:]
    try:
        return True, json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:  # noqa: BLE001
        return True, r.stdout.strip()


# ===========================================================================
# 1 · the remains-loop pill is an ICON (state legible, tooltip still defines it)
# ===========================================================================
_pill = INDEX.split('id="remainsPill"')[1].split("</button>")[0]
check("1a the pill carries an inline 17px stroke-1.8 SVG (the rail's recipe), not words",
      '<svg viewBox="0 0 24 24" width="17" height="17"' in _pill
      and 'stroke-width="1.8"' in _pill
      and "remains loop: off</button>" not in INDEX
      and ">remains loop:" not in _pill, _pill[:200])
check("1b the markup still defines the control on hover (title) and for a11y",
      'aria-pressed="false"' in _pill and "remains loop: off" in _pill
      and "Click to toggle." in _pill and 'data-call="toggleRemainsLoop"' in _pill)

_paint = fn(APPR, "_paintRemainsPill")
# The comment inside the painter NAMES textContent (it explains why it must not be
# written), so the check runs on the STRIPPED source: strings and comments blanked.
_paint_code = _strip_js(_paint)
check("1c _paintRemainsPill never writes textContent (a word pill again)",
      bool(_paint) and "textContent" not in _paint_code, _paint_code[:200])
check("1d it carries the STATE by aria-pressed and keeps the tooltip name",
      "el.setAttribute(\"aria-pressed\"" in _paint
      and 'el.setAttribute("aria-label", "remains loop: "' in _paint
      and 'el.title = "remains loop: "' in _paint
      and "Click to toggle." in _paint, _paint[:250])

# 2026-12-30 follow-up (operator: "I can't understand if it's now on or off"): ON is
# no longer a 16% tint with an accent glyph — it is a SOLID accent fill with the glyph
# in the dark ink colour, re-declared after the `.pill.sbox` reset. Measured in a real
# browser (probe in b8e4c91a2f07): the old tint computed to transparent in both states.
check("1e app.css marks the ON state as a solid fill (not a tint), after the sbox reset",
      '#topbar #remainsPill[aria-pressed="true"]' in CSS
      and "background: var(--acc);" in CSS.split('#topbar #remainsPill[aria-pressed="true"]')[1].split("}")[0]
      and "color: var(--bg);" in CSS.split('#topbar #remainsPill[aria-pressed="true"]')[1].split("}")[0]
      and CSS.find('#topbar #remainsPill[aria-pressed="true"] { background: var(--acc);')
          > CSS.find('#topbar .pill.sbox {'))
# INTENT CHANGE 2027-01-01 (operator, mobil bar with the issue icon ON): the box rules
# gained `min-width` (a flex child can shrink below its width without it), so the pin
# matches the shipped form — same 30/28/25 box as every neighbour.
check("1f every phone tier gives it the same box as its neighbours (30/28/25 px)",
      "#topbar #remainsPill { width: 30px; min-width: 30px; height: 30px; min-height: 30px; padding: 0; }" in CSS
      and "#topbar #remainsPill { width: 28px; min-width: 28px; height: 28px; min-height: 28px; }" in CSS
      and "#topbar #remainsPill { width: 25px; min-width: 25px; height: 25px; min-height: 25px; }" in CSS)
check("1g the landscape rail keeps it a 30x26 glyph like the approvals chip",
      "#topbar #remainsPill { padding: 0; width: 30px; height: 26px; min-height: 26px; }" in CSS)

# the REAL painter, driven under node with a fake element
_js1 = (
    "function el(){};\n"
    "const e = { attrs: {}, setAttribute(k,v){ this.attrs[k]=v; }, hidden:true, className:'', title:'' };\n"
    + "function _paintRemainsPill(el, enabled) " + _paint + "\n"
    "_paintRemainsPill(e, true);\n"
    "const on = { cls: e.className, pressed: e.attrs['aria-pressed'], title: e.title,\n"
    "             label: e.attrs['aria-label'], text: (e.textContent === undefined ? null : e.textContent) };\n"
    "_paintRemainsPill(e, false);\n"
    "const off = { cls: e.className, pressed: e.attrs['aria-pressed'], title: e.title,\n"
    "              label: e.attrs['aria-label'], text: (e.textContent === undefined ? null : e.textContent) };\n"
    "console.log(JSON.stringify({on, off}));\n"
)
_ok1, _out1 = node(_js1)
check("1h node: the painter flips aria-pressed, never writes text, names the state",
      _ok1 and isinstance(_out1, dict)
      and _out1["on"]["pressed"] == "true" and _out1["off"]["pressed"] == "false"
      and _out1["on"]["text"] is None and _out1["off"]["text"] is None
      and "remains loop: on" in _out1["on"]["title"]
      and "remains loop: off" in _out1["off"]["label"], _out1)

# ===========================================================================
# 2 · the Longrun logo disappears on mobile
# ===========================================================================
def _block(css, at, span=1400):
    """The text after marker `at` — "" when the marker is GONE, so a reformatted
    media query fails the CHECK instead of raising IndexError out of the pin (review
    ai:4:0)."""
    i = css.find(at)
    return css[i + len(at): i + len(at) + span] if i != -1 else ""


_B640 = _block(CSS, "@media (max-width: 640px) and (min-height: 501px)")
check("2a the portrait phone tier hides the logo entirely (not shrunk to a mark)",
      "#topbar .logo { font-size: 0; display: none; }" in _B640, _B640[:200])
_LAND = _block(CSS, "@media (orientation: landscape) and (max-height: 500px)", 1800)
check("2b the landscape phone rail hides it too (the operator said mobile mode)",
      "#topbar .logo { font-size: 0; padding: 0; margin: 0; display: none; }" in _LAND,
      _LAND[:300])
check("2c the desktop wordmark is untouched (the base rule still paints it)",
      "header .logo { font-weight: 700;" in CSS
      and "display: inline-flex; align-items: center; gap: 8px;" in CSS
      and CSS.count("#topbar .logo { font-size: 0; display: none; }") == 1)
check("2d the bar stays a horizontal scroller on a phone, so nothing is clipped",
      "header { flex-wrap: nowrap; overflow-x: auto; }" in CSS)

# ===========================================================================
# 3 · the mobile tab bar is reachable and works on EVERY top-level page
# ===========================================================================
_app_open = INDEX.index('<main id="app">')
_app_close = INDEX.index("</main>")
_tb = INDEX.index('id="tabbar"')
check("3a #tabbar is body chrome now — OUTSIDE #app (the inert / display:none gate)",
      _tb > _app_close and _app_open < _app_close,
      (_app_open, _app_close, _tb))
check("3b the desktop base still hides it and the phone block still makes it flex",
      "#tabbar { display: none; }" in CSS
      and "display: flex; border-top: 1px solid var(--line); background: var(--menubg);" in CSS)
check("3c the Control deck ends ABOVE the bar and the bar stays on top of it",
      "body.control-on #controlView { bottom: var(--sf-bottombar, 0px); }" in CSS
      # review (ai:1:0): the bar sits on top of ALL three top-level pages, and Artifacts /
      # Market reserve the SAME bottom band so no row can hide behind the navigation.
      and "body.control-on #tabbar, body.artifacts-on #tabbar, body.market-on #tabbar { z-index: 21; }" in CSS
      and "body.artifacts-on #artifactsView, body.market-on #marketView {" in CSS
      and "padding-bottom: calc(42px + var(--sf-bottombar, 0px));" in CSS)

_ot = fn(FEED, "openTab")
check("3d a tab tap from Control/Artifacts/Market returns to the Sessions page first",
      'document.body.classList.contains("control-on")' in _ot
      and 'document.body.classList.contains("artifacts-on")' in _ot
      and 'document.body.classList.contains("market-on")' in _ot
      and "try { showSessions(); } catch (_) {}" in _ot, _ot[:300])
check("3e that page switch happens BEFORE the tab state is read",
      _ot.find("showSessions()") != -1
      and _ot.find("showSessions()") < _ot.find("const btn = document.querySelector('#tabbar button"),
      _ot[:200])
check("3f the sessions tab re-reads the rail as the drawer opens",
      'if (t.side === "left") loadSessions();' in _ot, _ot[:300])
check("3g 15-feed imports the door it calls (no bare global)",
      "showSessions" in FEED.split("from './23-layout-boot.js'")[0].rsplit("import", 1)[1])

check("3h with NO active session the rail opens its groups (first-run only)",
      SESS.count("_openFirstNoSess") >= 4
      and "_openFirstNoSess = !sessionId;" in SESS
      # ONE shared owner (review ai:2:0): it widens BOTH the local `open` list the paint
      # reads (open.indexOf) and the persisted one, or the rows stay built collapsed.
      and "function _openAllGroupsFirstRun(open, groups)" in SESS
      and SESS.count("if (_openFirstNoSess) open = _openAllGroupsFirstRun(open, groups);") == 2)
check("3i that open-all never fights a manual collapse-all on a later paint",
      "if (!sessionId && (!_openGroups() || !_openGroups().length))" not in SESS)

# ===========================================================================
# 4 · a cleared session ALWAYS repaints an empty transcript
# ===========================================================================
_door = fn(FEED, "_repaintClearedSession")
_run = fn(FEED, "_clearRepaintRun")
check("4a ONE door owns a clear and wipes through the single wipe owner",
      bool(_door) and bool(_run) and "_paintHistoryStart();" in _run
      and "loadHistory();" in _run and "loadPlan();" in _run
      and "loadSessions();" in _door and "_clearRepaintRun" in _door,
      (_door[:200], _run[:200]))
check("4a2 the burst is COALESCED — a bulk reset-all fires ~30 events, one repaint",
      "let _clearRepaintT = 0;" in FEED
      and "if (!_clearRepaintT) _clearRepaintT = setTimeout(_clearRepaintRun" in FEED)
check("4b the live listener routes to that door (no inline second wipe)",
      '_repaintClearedSession(d && d.session)' in FEED
      and 'if (!d.session || d.session === sessionId) { $("log").innerHTML' not in FEED)
check("4c the replay table routes to the same door (it used to skip the wipe)",
      '"session.cleared": ev => _repaintClearedSession(ev && ev.session),' in FEED
      and '"session.cleared": () => { loadSessions(); if (sessionId) loadHistory(); }' not in FEED)

# the REAL door, driven under node: the wipe must fire even with NO active session
_js4 = (
    "let sessionId = null;\n"
    "const calls = [];\n"
    "function $(){ return { set innerHTML(v){ calls.push('wipe'); } }; }\n"
    "function _forgetTodoOpenState(sid){ calls.push('todo:' + sid); }\n"
    "function _forgetChatScrollState(sid){ calls.push('scroll:' + sid); }\n"
    "function _paintHistoryStart(){ calls.push('paintHistoryStart'); }\n"
    "function loadHistory(){ calls.push('loadHistory'); }\n"
    "function loadPlan(){ calls.push('loadPlan'); }\n"
    "function loadSessions(){ calls.push('loadSessions'); }\n"
    + "function _clearRepaintRun() " + _run + "\n"
    + "let _clearRepaintT = 0, _clearRepaintSid = null;\n"
    # a synchronous timer stub: the 120 ms coalescing window is flushed at once
    + "function setTimeout(fn) { fn(); return 0; }\n"
    + "function _repaintClearedSession(sid) " + _door + "\n"
    "const out = {};\n"
    "calls.length = 0; sessionId = 'me'; _repaintClearedSession('me'); out.same = calls.slice();\n"
    "calls.length = 0; sessionId = 'me'; _repaintClearedSession('other'); out.other = calls.slice();\n"
    "calls.length = 0; sessionId = null; _repaintClearedSession('anyone'); out.none = calls.slice();\n"
    "calls.length = 0; sessionId = 'me'; _repaintClearedSession(undefined); out.named_none = calls.slice();\n"
    "console.log(JSON.stringify(out));\n"
)
_ok4, _out4 = node(_js4)
check("4d node: the cleared ACTIVE session wipes, resets and reloads its transcript",
      _ok4 and isinstance(_out4, dict)
      and "paintHistoryStart" in _out4["same"] and "loadHistory" in _out4["same"]
      and "loadPlan" in _out4["same"] and "loadSessions" in _out4["same"]
      and "todo:me" in _out4["same"] and "scroll:me" in _out4["same"], _out4)
check("4e node: a clear with NO active session still wipes the stale pane "
      "(the reset-all case: loadHistory() alone bails on a falsy sessionId)",
      _ok4 and isinstance(_out4, dict)
      and "paintHistoryStart" in _out4["none"] and "loadHistory" in _out4["none"], _out4)
check("4e2 node: a clear event that NAMES no session is not a blanket wipe "
      "(an OPEN transcript survives an unattributed clear)",
      _ok4 and isinstance(_out4, dict)
      and "paintHistoryStart" not in _out4["named_none"], _out4)
check("4f node: a clear of ANOTHER session leaves the open transcript alone "
      "(but still refreshes the rail and forgets that session's UI state)",
      _ok4 and isinstance(_out4, dict)
      and "loadHistory" not in _out4["other"]
      and "loadSessions" in _out4["other"] and "todo:other" in _out4["other"], _out4)

print("\n---\nc4a7e91b3d02: %d/%d PASS" % (sum(R), len(R)))
sys.exit(0 if all(R) else 1)
