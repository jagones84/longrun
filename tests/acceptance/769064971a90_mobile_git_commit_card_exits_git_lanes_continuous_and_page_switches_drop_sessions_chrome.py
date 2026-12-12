#!/usr/bin/env python3
"""769064971a90 — phone Git: the commit card can be closed, lanes stay continuous,
and a top-level page switch drops the Sessions chrome.

WHY (measured 2026-12-12, CDP mobile viewport 393x852 at the saved 150% zoom):
  A. `#gitTip` is opened by a LONG PRESS on a phone. It had no close control and
     nothing listened for an outside tap, so it could not be dismissed (measured:
     0 buttons in the card). It opened at y=12, OVER the 78px top bar, so the
     page tabs underneath were unreachable — "sometimes clicking the upper tabs
     doesnt change the page" was the same defect.
  B. The lane SVG starts after [4px row padding + 13.5px chevron + gap]. The day
     header is NOT a `.gitgrow`, so the phone's 5px row gap never reached it: at
     every day separator its lane started 4.5 visual px right of the rows above
     and below (measured x=85 rows vs x=89.5 header) — a visible break in every
     coloured line, mobile only. The expanded commit's lane gutter had the mirror
     bug: it started at the block's left edge (measured block lane x=58 vs the
     row's x=85), so opening a commit shifted every continued lane 27px sideways.
  C. The composer strip dropup (#csBody z70), goal menu (z90), slash menu (z80)
     and commit card (z60) paint ABOVE the Control overlay (z20), so an open one
     stayed on top after switching to Control/Market ("the goal and other menus
     on bar upper to msg box do not disappear").

Contract:
  A) the card has a ✕ exit, an outside tap and Escape close it, and its top is
     clamped BELOW the top bar;
  B) the day header shares the rows' 5px gap on a phone and the expanded commit's
     lane gutter starts where the row's lane SVG starts (21px / 18px on a phone);
  C) every top-level switch closes the Sessions chrome, and the page states hide
     those popovers as a layout guarantee.

Deterministic, offline: static pins on the WebUI sources.
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:240]) if detail and not ok else ""))


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


GIT = read("webui", "assets", "app", "20-git.js")
BOOT = read("webui", "assets", "app", "23-layout-boot.js")
CSS = read("webui", "assets", "app.css")

# --- A: the commit card has real exits and never covers the top bar ----------
tip_el = re.search(r"function _gitTipEl\(\)\s*\{(.*?)\n\}", GIT, re.S)
tip_body = tip_el.group(1) if tip_el else ""
check("A1 the card renders an explicit close control",
      'data-gittip-close' in GIT and 'class="gittip-x"' in GIT)
check("A2 that control calls the ONE hide function",
      'closest("[data-gittip-close]")' in tip_body and "_gitTipHide();" in tip_body)
check("A3 a tap outside the card closes it (capture pointerdown)",
      'document.addEventListener("pointerdown"' in tip_body
      and "tip.contains(ev.target)" in tip_body)
check("A4 Escape closes it", 'ev.key === "Escape"' in tip_body and "_gitTipHide();" in tip_body)
check("A5 the card's top is clamped below the top bar, not at 8px",
      'getElementById("topbar")' in GIT
      and "barEl.getBoundingClientRect().bottom" in GIT
      and "top = Math.max(minTop, Math.min(top, maxTop));" in GIT)
check("A6 the exit has a thumb-sized style", "#gitTip .gittip-x" in CSS and "width: 30px" in CSS)

# --- B: continuous lanes ------------------------------------------------------
# The two gap rules must live in the SAME phone breakpoint, next to each other.
_row_gap = CSS.find(".gitsc .git-graph > .gitgrow { gap: 5px; }")
_day_gap = CSS.find(".gitsc .gitgday { gap: 5px; }")
check("B1 the phone day header shares the rows' 5px gap",
      _row_gap >= 0 and _day_gap >= 0 and 0 < _day_gap - _row_gap < 2000)
check("B2 the expanded commit's lane gutter starts where the row's lane starts",
      ".gitsc .gitcfiles.gitcfiles-lanes { box-sizing: border-box; padding-left: 21px; }" in CSS
      and ".gitsc .gitcfiles.gitcfiles-lanes { padding-left: 18px; }" in CSS
      and 0 < CSS.find(".gitsc .gitcfiles.gitcfiles-lanes { padding-left: 18px; }") - _day_gap < 2000)
check("B3 the class is emitted exactly when the gutter is drawn",
      "gitcfiles' + (laneGut ? \" gitcfiles-lanes\" : \"\")" in GIT)

# --- C: a page switch owns the row ------------------------------------------
chrome = re.search(r"function _closeSessionsChrome\(\)\s*\{(.*?)\n\}", BOOT, re.S)
chrome_body = chrome.group(1) if chrome else ""
check("C1 the switch closes the strip, the goal menu and the commit card",
      "_csReturn()" in chrome_body and "goalMenuClose()" in chrome_body
      and "_gitTipHide()" in chrome_body)
check("C2 it also hides the remaining Sessions popovers",
      all(('"%s"' % i) in chrome_body for i in
          ("plusMenu", "slashMenu", "moreMenu", "modelMenu", "qmodeMenu")))
# C2b is the critical-review guard, not a style preference: #artCtx is the shared
# generic context menu that Market/Artifacts legitimately open. Hiding it on a page
# switch, or via the page-state CSS guard, would kill a working surface (2026-12-12).
check("C2b the shared context menu (#artCtx) is NOT torn down by a page switch",
      '"artCtx"' not in chrome_body)
check("C3 every top-level page calls it (control, artifacts, market)",
      BOOT.count("_closeSessionsChrome();") >= 3)
check("C4 the layout guarantee hides them on all three page states",
      "body.control-on #csBody" in CSS and "body.control-on #gitTip" in CSS
      and "body.market-on #gitTip" in CSS and "body.artifacts-on #gitTip" in CSS)
check("C5 and it never hides the shared context menu on any page state",
      "#artCtx" not in CSS)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
