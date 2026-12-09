#!/usr/bin/env python3
"""1d1f8a595951 — git tab, rail reorder, one shared plan map.

WHY (operator 2026-12-10, three reports in one batch):
  1. Mobile rail still too tall: third compact pass (1px in a section, 0/2px
     between tiers, 2px top/foot). Buttons stay 30px — only air goes.
     Rail order judged and fixed: runtime | objects | chat | panel jumps. The
     chat group moved above the jumps — on a short screen the mid column
     scrolls and the bottom falls off first; chat controls are touched while
     writing, jumps are occasional navigation.
  2. The phone bottom bar gains Source Control: a git tab (branch glyph, the
     rail jump's own icon) opens the right drawer on the git section.
  3. RH Plan panel + strip compact list coalesced: ONE glyph/meaning map
     (PLAN_MARK/PLAN_WHY in 13-plan-goal.js, read by taskTree and
     renderTaskList). Strip rows gain the RH justification on hover
     (_planTitle: label + status + meaning + recorded reason) and right-click
     jumps to the constellation on that node. Lifecycle actions stay in the
     ONE detail (graphNodeAction) — shared, never copied.

Run: python3 tests/acceptance/1d1f8a595951_mobile_bottom_bar_gains_git_source_panel_tab_rail_order_runtime_objects_chat_jumps_single_shared_plan_glyph_map_with_hover_justification_and_constellation_jump_in_strip.py
"""
import io
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(rel):
    with io.open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


INDEX = _read("webui/index.html")
APP_CSS = _read("webui/assets/app.css")
GOAL = _read("webui/assets/app/13-plan-goal.js")
MODELS = _read("webui/assets/app/14-models-approvals.js")
FEED = _read("webui/assets/app/15-feed.js")
BOOT = _read("webui/assets/app/23-layout-boot.js")

# 1. rail: order + third compact pass.
_tb = INDEX.split('id="toolsBar"')[1].split("</aside>")[0] \
    if 'id="toolsBar"' in INDEX else ""
check("rail order is runtime | objects | chat | jumps | foot",
      _tb.find('id="inspJumpRuntime"') < _tb.find('id="dockBtn"')
      and _tb.find('id="kbSessionBtn"') < _tb.find('id="chatViewSec"')
      and _tb.find('id="chatViewSec"') < _tb.find('id="inspJump"')
      and _tb.find('id="inspJump"') < _tb.find('id="langBtn"'))
check("mobile gaps are 1px in-section",
      bool(re.search(r"#toolsBar \.tb-mid\s*\{\s*gap\s*:\s*1px", APP_CSS))
      and bool(re.search(r"#toolsBar \.tb-sec\s*\{\s*gap\s*:\s*1px", APP_CSS)))
check("mobile tiers keep only a 2px hairline gap",
      "#toolsBar .tb-sec + .tb-sec { margin-top: 0; padding-top: 2px; }" in APP_CSS)
check("buttons stay 30px touch targets",
      "width: 30px; height: 30px" in APP_CSS)

# 2. git tab in the phone bar.
_tab = INDEX.split('id="tabbar"')[1].split("</div>")[0] \
    if 'id="tabbar"' in INDEX else ""
check("phone bar carries a git tab",
      'data-tab="git"' in _tab and 'aria-label="git"' in _tab)
_gb = _tab.split('data-tab="git"')[1].split("</button>")[0] \
    if 'data-tab="git"' in _tab else ""
check("git tab wears the 20px rail-branch anatomy",
      "<svg" in _gb and 'width="20"' in _gb
      and "M6.5 8.2v7.6" in _gb and "<span>git</span>" in _gb)
check("git opens the right drawer on Source Control",
      'git:      { side: "right", insp: "git" }' in FEED
      or 'git: { side: "right", insp: "git" }' in FEED)
check("drawer toggle keeps an active git tab",
      '["tasks", "context", "git", "feed"]' in BOOT)

# 3. one shared plan map, strip gains justification + constellation.
check("single glyph map lives in 13-plan-goal.js",
      "const PLAN_MARK = " in GOAL and "const PLAN_WHY = " in GOAL
      and "function _planTitle(n)" in GOAL)
check("RH taskTree reads the shared map (no local copy)",
      "PLAN_MARK" in MODELS and "PLAN_WHY" in MODELS
      and "{ todo: " not in MODELS.split("function taskTree")[1].split("function ")[0])
check("strip rows read the shared map + hover (no local map)",
      "PLAN_MARK[st]" in GOAL and "_planTitle(n)" in GOAL
      and '{ done: "' not in GOAL)
check("hover carries the recorded reason (RH justification)",
      'n.reason' in GOAL.split("function _planTitle")[1].split("function renderTaskList")[0])
check("strip right-click jumps to the constellation",
      "oncontextmenu" in GOAL and "_showInConstellation(n)" in GOAL)
check("shared map exported for the RH module",
      "PLAN_MARK" in GOAL.split("// M3: module exports")[1]
      and "PLAN_WHY" in GOAL.split("// M3: module exports")[1])
check("lifecycle actions stay in the one detail (not duplicated)",
      "graphNodeAction" in GOAL and GOAL.count("function graphNodeAction") == 1)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
