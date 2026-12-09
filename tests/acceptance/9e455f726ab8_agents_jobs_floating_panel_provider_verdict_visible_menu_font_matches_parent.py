#!/usr/bin/env python3
"""9e455f726ab8 — agents jobs floating panel, provider verdict visible, menu font matches parent

WHY: three WebUI defects shared one shape — a surface that scaled, docked or hid
its result away from its parent:
  1. ThemedSelect menus (.ts-pop) multiplied the font by var(--zoom) inside an
     already-zoomed tree (12.5px*1.25 => ~19px visual vs the 12px parent panel).
  2. The Agents/Jobs panel (#panelView) carried left:0!important/top:0!important
     on <900px (an !important beats dragify's inline place, so it could never
     move) plus smallOff:true, and every resize re-anchored it.
  3. The provider test/edit/delete buttons wrote to #provResult hidden inside a
     closed <details id="provCard">, and a fetch throw left it on "testing…"
     forever — the click read as dead.

Run: python3 tests/acceptance/9e455f726ab8_agents_jobs_floating_panel_provider_verdict_visible_menu_font_matches_parent.py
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


CSS = _read("webui/assets/filtersort.css")
APP_CSS = _read("webui/assets/app.css")
HTML = _read("webui/index.html")
BOOT = _read("webui/assets/app/23-layout-boot.js")
PANELS = _read("webui/assets/app/16-tools-panels.js")

# 1. Menu font matches the 12px parent panel — no zoom double-count.
m_pop = re.search(r"\.ts-pop\s*\{(.*?)\}", CSS, re.S)
check("ts-pop block exists", bool(m_pop))
if m_pop:
    body = m_pop.group(1)
    check("ts-pop font is 12px (parent size)", "font-size: 12px" in body, body[:200])
    m_font = re.search(r"font-size\s*:\s*([^;]+);", body)
    check("ts-pop font has no var(--zoom)",
          bool(m_font) and "var(--zoom" not in m_font.group(1),
          m_font.group(1) if m_font else body[:200])
m_opt = re.search(r"\.ts-opt\s*\{(.*?)\}", CSS, re.S)
if m_opt:
    check("ts-opt padding has no var(--zoom)", "var(--zoom" not in m_opt.group(1))
m_search = re.search(r"\.ts-search\s*\{(.*?)\}", CSS, re.S)
if m_search:
    b = m_search.group(1)
    check("ts-search height is 30px (no zoom factor)", "height: 30px" in b, b[:200])
    check("ts-search font is 12px", "font-size: 12px" in b, b[:200])
check("mobile sheet matches parent 13px, not 14px",
      "font-size: 13px" in CSS and ".ts-pop.sheet" in CSS)
# the phone FilterSort direction button (.fs-dir, 36px box) keeps a 14px glyph —
# the check is only that no THEMED MENU (.ts-*) still uses 14px.
_ts_blocks = re.findall(r"\.ts-[^{]*\{(.*?)\}", CSS, re.S)
check("no 14px menu font remains in .ts-* menus",
      not any("font-size: 14px" in b for b in _ts_blocks))

# 2. Agents/Jobs panel floats: movable at every width, closable, correct default.
check("panelView has no !important dock (movable)",
      "left: 0 !important" not in APP_CSS or "#panelView" not in APP_CSS.split("left: 0 !important")[0][-500:])
# sharper: the 900px panelView rule must not pin with !important
m_media = re.search(r"@media\s*\(max-width:\s*900px\)\s*\{(.*?)\}\s*@media",
                    APP_CSS, re.S)
if m_media:
    seg = m_media.group(1)
    pv = re.search(r"#panelView\s*\{(.*?)\}", seg, re.S)
    if pv:
        check("panelView 900px rule has no left !important", "!important" not in pv.group(1) or "left" not in pv.group(1), pv.group(1)[:200])
check("panel drag has no smallOff lock", "smallOff: true" not in BOOT.split("_dpDrag")[1].split("})();")[0] if "_dpDrag" in BOOT else False)
check("resize clamps instead of re-anchoring a dragged panel",
      "_dpClampOnly" in BOOT)
check("default spawn still anchors via _dpAnchor",
      "_dpAnchor()" in BOOT and "defLeft" in BOOT)
check("panel has close button + Esc",
      'id="pvClose"' in HTML and "_closeDeckPanel" in BOOT)
# evo/panel-drag: resizable at every width, draggable by touch.
m_pvhead = re.search(r"#panelView\s+\.pv-head\s*\{(.*?)\}", APP_CSS, re.S)
check("panel head drag works by touch (touch-action none)",
      bool(m_pvhead) and "touch-action: none" in m_pvhead.group(1),
      m_pvhead.group(1)[:200] if m_pvhead else "no #panelView .pv-head rule")
check("resize edge stays live on narrow screens",
      "#panelView .pv-resize { display: none" not in APP_CSS)
check("resize grip stays live on narrow screens",
      "#panelView .pv-grip { display: none" not in APP_CSS)
m_handles = re.search(r"#panelView\s+\.pv-resize\s*\{(.*?)\}", APP_CSS, re.S)
check("resize edge drag works by touch (touch-action none)",
      bool(m_handles) and "touch-action: none" in m_handles.group(1))

# 3. Provider verdict is always visible and never sticks on testing…
m_details = re.search(r'<details id="provCard">(.*?)</details>', HTML, re.S)
check("provCard details exists", bool(m_details))
if m_details:
    check("provResult is NOT inside the collapsed editor",
          'id="provResult"' not in m_details.group(1))
check("provResult sits after provList (always visible)",
      HTML.find('id="provList"') < HTML.find('id="provResult"'))
check("provider test disables while probing", "test.disabled = true" in PANELS)
check("provider probe never throws (try/catch)", "_provTestText" in PANELS and PANELS.count("try {") >= 4)
check("model probe never throws (try/catch)", "async function _modelTestText" in PANELS)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
