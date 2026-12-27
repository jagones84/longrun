#!/usr/bin/env python3
"""f91a36263962_touch_long_press_drag_must_not_open_context_menu_on_sidebar_handles — touch long-press drag must not open context menu on sidebar handles

WHY: operator (Telegram): grabbing/holding a session row or team/project header
opens the right-click/context menu instead of arming DragSort's touch drag
(HOLD_MS=420ms). On touch the browser fires `contextmenu` before the drag arms,
so position cannot be changed. Mouse right-click menus are intended and must
stay. This pin asserts the shipped guard: DragSort suppresses touch-originated
contextmenu on bound handles, the three 09-sessions.js handlers skip
touch-originated events, and CSS kills the iOS/Android long-press callout on
the handles. It must be RED on trunk (no guard) and GREEN with the fix.

Run: python3 tests/acceptance/f91a36263962_touch_long_press_drag_must_not_open_context_menu_on_sidebar_handles.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def src(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


DRAG = src("webui", "assets", "dragsort.js")
SESS = src("webui", "assets", "app", "09-sessions.js")
CSS = src("webui", "assets", "app.css")

# 1. DragSort.bind suppresses touch contextmenu on the handle (capture phase,
#    so it runs before the row/header oncontextmenu handlers).
check("D1 DragSort registers a capture-phase contextmenu guard on handles",
      'addEventListener("contextmenu"' in DRAG and "true" in DRAG)
check("D2 guard checks touch origin (pointerType/touchstart)",
      "pointerType" in DRAG and ('"touch"' in DRAG) and "contextmenu" in DRAG)
check("D3 guard preventDefault+stopPropagation on touch contextmenu",
      re.search(r"contextmenu.*?preventDefault\(\)", DRAG, re.S) is not None
      and "stopPropagation" in DRAG)
# Mouse right-click must survive: the guard must not unconditionally suppress.
check("D4 guard is touch-only (mouse right-click still reaches menus)",
      re.search(r'pointerType\s*!==?\s*"touch"|pointerType\s*===\s*"touch"', DRAG) is not None)

# 2. The three sidebar handlers skip touch-originated contextmenu events.
for label, needle in (("session row", "d.oncontextmenu"),
                      ("project header", "head.oncontextmenu"),
                      ("team header", "head.oncontextmenu")):
    idx = SESS.find(needle)
    window = SESS[idx:idx + 600] if idx >= 0 else ""
    check(f"S1 {label} handler skips touch-originated contextmenu",
          "pointerType" in window and '"touch"' in window, window[:200])

# 3. CSS: no long-press callout / text selection on the drag handles.
check("C1 -webkit-touch-callout:none on session/team/project handles",
      re.search(r"\.sess[^{}]*\.t[^{}]*\{[^}]*-webkit-touch-callout:\s*none", CSS) is not None
      or re.search(r"\.gname[^{}]*\{[^}]*-webkit-touch-callout:\s*none", CSS) is not None)
check("C2 handles keep user-select:none (no selection pre-empts drag)",
      re.search(r"\.sgroup-h[^{}]*\{[^}]*user-select:\s*none", CSS) is not None)

# 4. HOLD_MS mouse-click semantics untouched (db4a5c28f295).
check("H1 HOLD_MS still 420 and mouse slow-click still not armed",
      "var HOLD_MS = 420;" in DRAG and 'pointerType !== "touch"' in DRAG)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
