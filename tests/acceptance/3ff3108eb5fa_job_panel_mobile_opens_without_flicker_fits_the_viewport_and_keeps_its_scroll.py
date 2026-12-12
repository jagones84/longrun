#!/usr/bin/env python3
"""3ff3108eb5fa — the hosted Jobs panel opens ONCE, fits a phone, keeps its scroll.

WHY (measured 2026-12-12, CDP mobile viewport 393x852, zoom 1.5):
  - `_showJobInControl` posted `longrun-focus-job` 10x at 350ms with no readiness
    check: the frame ran focusJob -> render + _loadDetail + a smooth scroll 10
    times (24 renders, 10 GETs) and the window visibly flickered for ~3.5s.
  - the saved desktop geometry (1731x637 layout px) was clamped with a 48px
    grab strip into a 262px layout viewport: the window sat at left=321 of a
    393px screen, only ~72px visible and unreachable.
  - the 5s poll replaces `#jobs.innerHTML`, which re-created the board scroller
    and reset its horizontal position (measured 220 -> 0) every five seconds
    ("the strategic view goes crazy after a while").
  - the host open burst (show-panel + scope-session + scope-filter) triggered
    two refreshes in a row; and the async session pin resolved AFTER the
    operator picked the map's ALL scope and yanked it back to one agent.

Contract:
  A) ONE focus message, posted when the frame is ready — no retry loop;
  B) a narrow viewport FILLS the free box (desktop geometry is not applied),
     a resize re-anchors, and free drag is disabled under 900px;
  C) the jobs render restores BOTH scroll axes across the 5s re-render;
  D) the open burst coalesces into one refresh and a focus never overrides ALL;
  E) the phone head FITS: opening pins the window at scrollLeft 0 (focusing ×
     used to scroll the overflow row 44px sideways and clip the first tab and
     the iframe), and the tab strip owns its own scroll instead of widening it.

Deterministic, offline: static pins on the WebUI sources.
Run: python3 tests/acceptance/3ff3108eb5fa_job_panel_mobile_opens_without_flicker_fits_the_viewport_and_keeps_its_scroll.py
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


PLAN = read("webui", "assets", "app", "13-plan-goal.js")
BOOT = read("webui", "assets", "app", "23-layout-boot.js")
SETW = read("webui", "assets", "app", "17-settings-window.js")
JOBS = read("webui", "assets", "orbit", "06-jobs.js")
ORBIT = read("webui", "assets", "orbit", "09-app.js")
CSS = read("webui", "assets", "app.css")

# --- A: one readiness-gated focus message, no interval loop ------------------
m = re.search(r"async function _showJobInControl\(jid\)\s*\{(.*?)\n\}", PLAN, re.S)
body = m.group(1) if m else ""
check("A1 _showJobInControl exists", bool(body))
check("A2 the focus is posted through the readiness gate, once",
      body.count("longrun-focus-job") == 1 and "_dpPostReady(" in body)
check("A3 no retry interval remains in the open path", "setInterval" not in body)

# --- B: a phone gets the FULL free box, never the desktop place --------------
check("B1 a narrow-viewport helper uses the stylesheet's 900px breakpoint",
      "function _dpNarrow" in BOOT and "(max-width: 900px)" in BOOT)
check("B2 a narrow open fills the free box and ignores the saved geometry",
      re.search(r"if \(_dpNarrow\(\)\)\s*\{\s*el\.style\.left = \"8px\"", BOOT) is not None
      and "vw - 16" in BOOT)
check("B3 a clamp on a narrow viewport re-anchors instead of squeezing",
      re.search(r"if \(_dpNarrow\(\)\) \{ _dpAnchor\(\); return; \}", BOOT) is not None)
check("B4 a viewport resize re-anchors on narrow",
      re.search(r"if \(_dpNarrow\(\)\) _dpAnchor\(\);", BOOT) is not None)
check("B5 a phone drag cannot park the window off-screen",
      "freeMode" in SETW
      and re.search(r'freeMode = !!opts\.free && !\(window\.matchMedia && window\.matchMedia\("\(max-width: 900px\)"\)\.matches\)', SETW) is not None)
check("B6 a phone box is not saved over the desktop place",
      re.search(r"onEnd: \(b\) => \{\s*//[^\n]*\n\s*//[^\n]*\n\s*if \(_dpNarrow\(\)\) return;", BOOT) is not None)

# --- C: the 5s re-render keeps the job list / board scroll -------------------
check("C1 the list scroll is captured and restored",
      "_keepTop" in JOBS and "_jobsEl.scrollTop = _keepTop" in JOBS)
check("C2 the board's horizontal scroll survives the rebuild",
      "_keepLeft" in JOBS and ".querySelector(\".jobboard\")" in JOBS
      and "_newBoard.scrollLeft = _keepLeft" in JOBS)

# --- D: the open burst is one refresh; a focus never overrides ALL -----------
check("D1 the deck coalesces a message burst into one refresh",
      "requestRefresh(){" in ORBIT and "this._rfDebounce" in ORBIT)
check("D2 both scope messages use the coalescer",
      ORBIT.count("app.requestRefresh();") >= 2 and "app.refresh();" not in ORBIT)
check("D3 a session pin can no longer yank the map out of ALL",
      '__orbitApp.tac.mode !== "all"' in ORBIT)

# --- E: the phone head fits; × focus cannot scroll the window sideways ------
check("E1 opening pins the window at the top-left (× focus cannot shift it)",
      re.search(r'pvClose"\)\.focus\(\);[\s\S]{0,400}?el\.scrollLeft = 0; el\.scrollTop = 0;', BOOT) is not None)
check("E2 the narrow tab strip owns its own scroll and keeps the buttons visible",
      "#panelView .pv-tabs { flex: 1 1 auto; min-width: 0; overflow-x: auto;" in CSS
      and "#panelView .u-f1 { display: none; }" in CSS
      and "#panelView .pv-tabs button { flex: 0 0 auto; padding: 4px 5px; }" in CSS)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
