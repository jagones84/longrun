#!/usr/bin/env python3
"""e0612dfd313b — rail-foot voice language icon, compact mobile rail, palette session jump.

WHY (operator 2026-12-10, three reports in one batch):
  1. The it/en voice control sat in the composer row where horizontal space is
     scarce. It is now a globe ICON in the tool rail FOOT, ABOVE the three dots,
     in the rail's own anatomy (30px ghost, 17px stroke-1.8 SVG); it/en lives in
     its popover, opening left like the more menu. Same ONE reader (_sttLang),
     same lr.sttLang memory — only the surface moved.
  2. In mobile mode not all rail icons fit: the gaps compact further (2px in a
     section, 2/4px between, 4px top). The 30px buttons never shrink — only air
     goes — and the cluster scrolls, so every icon stays reachable.
  3. The palette's session rows did nothing: the run stayed on the page the
     palette was opened from (market/control) with no chat and no LH selection.
     A session pick is now the rail-row gesture: back to chat, selectSession,
     then reveal + flash the LH row — each step guarded, and selectSession no
     longer throws when #log is absent.

Run: python3 tests/acceptance/e0612dfd313b_rail_foot_voice_language_icon_menu_above_more_dots_compact_mobile_toolsbar_gaps_palette_session_click_switches_session_opens_chat_and_reveals_lh_row.py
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
VOICE = _read("webui/assets/app/07-voice.js")
BOOT = _read("webui/assets/app/23-layout-boot.js")
SESS = _read("webui/assets/app/09-sessions.js")

# 1. voice language: rail-foot globe icon above the three dots, it/en in popover.
_tb = INDEX.split('id="toolsBar"')[1].split("</aside>")[0] \
    if 'id="toolsBar"' in INDEX else ""
check("rail foot carries the voice-language icon",
      'id="langBtn"' in _tb and 'id="langMenu"' in _tb, "toolsBar foot")
check("the icon sits ABOVE the three dots (before #moreBtn)",
      _tb.find('id="langBtn"') < _tb.find('id="moreBtn"') and 'id="moreBtn"' in _tb)
check("the icon wears the rail anatomy (ghost + 17px stroke-1.8 svg)",
      'id="langBtn"' in _tb
      and 'class="ghost" id="langBtn"' in _tb
      and "<svg" in _tb.split('id="langBtn"')[1].split("</button>")[0]
      and 'stroke-width="1.8"' in _tb.split('id="langBtn"')[1].split("</button>")[0])
_lang = re.search(r'id="langMenu".*?</div>', _tb, re.S)
_lm = _lang.group(0) if _lang else ""
check("the popover offers it", 'data-lang="it"' in _lm)
check("the popover offers en", 'data-lang="en"' in _lm)
check("the popover has no auto", "auto" not in _lm, _lm[:160])
check("the composer no longer carries the select (space is freed)",
      '<select id="sttLang"' not in INDEX)
check("one reader still feeds both paths",
      "function _sttLang()" in VOICE and "_sttLangHeader()" in VOICE
      and "_sttRecLang()" in VOICE)
check("the choice is still remembered per browser", "lr.sttLang" in VOICE)
check("the popover marks the choice with a check",
      'aria-checked' in _lm and "#langMenu .mi[aria-checked" in APP_CSS)
check("the popover opens left like the more menu",
      bool(re.search(r"#langMenu\s*\{[^}]*right\s*:\s*calc\(100%", APP_CSS)))

# 2. mobile rail: compact gaps, buttons untouched. Third pass 2026-12-10: 1px.
_mob = APP_CSS
check("mobile rail compacts the section gap",
      bool(re.search(r"#toolsBar \.tb-sec\s*\{\s*gap\s*:\s*1px", _mob)))
check("mobile rail compacts the mid gap",
      bool(re.search(r"#toolsBar \.tb-mid\s*\{\s*gap\s*:\s*1px", _mob)))
check("mobile buttons stay 30px touch targets",
      "width: 30px; height: 30px" in APP_CSS)
check("the cluster scrolls so every icon stays reachable",
      bool(re.search(r"#toolsBar \.tb-mid\s*\{[^}]*overflow-y\s*:\s*auto", APP_CSS)))

# 3. palette session rows: chat + switch + LH reveal, guarded.
_pal = BOOT[BOOT.find("async function loadPaletteDynamic"):]
_pal = _pal[:3000]
check("session pick returns to the chat first",
      "_closeDrawers()" in _pal and '_setTabbarActive("chat")' in _pal)
check("session pick switches the session", "selectSession(s)" in _pal)
check("session pick reveals the LH row", "revealActiveSession()" in _pal)
_sel = SESS[SESS.find("function selectSession("):SESS.find("function selectSession(") + 600]
check("selectSession survives a missing #log (no dead click)",
      'if (_log)' in _sel or '$("log")' not in _sel.split("saveChatScrollState")[0][-40:],
      _sel[:200])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
