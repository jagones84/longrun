#!/usr/bin/env python3
"""Rail tree fix: working expand/collapse, team-primary hierarchy, dot menus.

WHY (operator mandate 2026-12-26): (1) the sessions rail teams/agents tree did
not expand/collapse visually — measured root causes: DragSort armed a touch
hold as suppressClick so the following tap on a header was swallowed
(dragsort.js), and _toggleGroup trusted localStorage over the painted DOM so
a drifted stored list made the first click a no-op. (2) Boss/agent rows were
MORE highlighted than team headers (accent tint+text) — hierarchy inverted.
(3) The session three-dot menu was opacity:0 until hover (invisible on touch)
and the team menu had no organigram entry.

Run: python3 tests/acceptance/a89c7a3ca930_rail_tree_fix_toggle_hierarchy_menus.py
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


def _read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


js = _read("webui/assets/app/09-sessions.js")
css = _read("webui/assets/app.css")
drag = _read("webui/assets/dragsort.js")
boot = _read("webui/assets/app/23-layout-boot.js")

# 1. Toggle works: a hold alone never suppresses the click; the toggle flips
#    the painted DOM state and persists that same state.
check("drag: touch hold arms drag without suppressing the click",
      "state.suppressClick = true;\n        state.armed = true;" not in drag
      and "A hold alone must NOT suppress" in drag)
check("toggle flips the painted DOM state (not only localStorage)",
      'secs[0].classList.contains("collapsed")' in js
      and "_paintGroupOpen(sec, willOpen)" in js)
# Regression (operator 2026-12-26: "now i cant collapse expand teams"): the
# first version computed willOpen = !collapsed, i.e. it re-painted the CURRENT
# state — every click was a no-op. Polarity must be: collapsed -> open.
check("toggle polarity: a collapsed group OPENS on click (not a no-op repaint)",
      'secs.length ? secs[0].classList.contains("collapsed")' in js
      and '!secs[0].classList.contains("collapsed")' not in js)
check("toggle still persists the open list",
      "_rememberGroupOpen(key, willOpen)" in js
      and "sf_open_groups" in js)

# 2. Hierarchy: team header is primary; boss/agent rows plain/subordinate.
_boss = re.search(r"\.sess\.boss \{([^}]*)\}", css)
check("boss rows carry no accent tint",
      bool(_boss) and "background: transparent" in _boss.group(1)
      and "var(--acc)" not in _boss.group(1),
      _boss.group(1)[:120] if _boss else "no boss rule")
check("boss row title is plain text colour/weight",
      ".sess.boss .t { color: var(--txt); font-weight: 500; }" in css)
check("team header stays the sticky uppercase primary structure",
      ".sgroup-h {" in css and "text-transform: uppercase" in css
      and "position: sticky" in css)

# 3. Dot menus present and visible on BOTH row kinds (no hover-only).
check("session dot menu is visible without hover (opacity > 0 in base rule)",
      bool(re.search(r"\.sess \.menu-btn \{[^}]*opacity: \.55", css)))
check("team dot menu has a visible base opacity and a touch target",
      bool(re.search(r"\.sgroup-h \.gkebab \{[^}]*opacity: \.75", css))
      and "min-width: 22px" in css and "min-height: 22px" in css)
check("session rows render the dot menu element",
      '<span class="menu-btn"' in js)
check("team headers render the dot menu element",
      'class="gkebab"' in js)

# 3b. Team menu organigram entry reuses the ONE agent organigram door.
check("team menu offers Show organigram",
      'data-a="org">⬢ Show organigram</button>' in js)
check("team organigram reuses _showAgentInOrganigram (no second implementation)",
      "function _showTeamInOrganigram(g)" in js
      and "_showAgentInOrganigram(lead.id)" in js
      and js.count("_showAgentInOrganigram") >= 2)
check("team organigram focuses the lead (member with reports) else first member",
      "ag.reports && ag.reports.length" in js
      and "(g.sessions || [])[0]" in js)

# 4. Open-state is ONE synced truth (operator 2026-12-26: "sort filters and
#    drag sessions tools are not update for this still"): every painter goes
#    through _paintGroupOpen, which persists + repaints the aggregate button;
#    full re-renders (sort/filter/drag) seed from the PAINTED DOM, and the
#    expand-all button reads the DOM — storage is only the pre-first-paint
#    fallback, never a competing truth.
check("paint is the single writer (persist + button repaint in _paintGroupOpen)",
      "_rememberGroupOpen(sec.dataset.groupKey, willOpen);" in js
      and "_paintRailToggle();" in js)
check("re-render seeds open-state from painted DOM before clearing the box",
      "_paintedOpen" in js and "_hasPainted ? _paintedOpen.slice() : _openGroups()" in js
      and js.count("_paintedOpen.slice()") >= 2)
check("expand-all button reads the painted DOM, storage only as fallback",
      'secs.some(s => !s.classList.contains("collapsed"))' in boot)

# 5. Boss-before-reports invariant (operator 2026-12-26 screenshot: Lead below
#    its own reports): every rendered list passes through _bossFirstList, so
#    no sort key, filter, or stored drag order can put a report above its boss.
check("boss-first invariant helper exists and emits ancestors before descendants",
      "const _bossFirstList = list =>" in js
      and "info.ancestors.slice().reverse().forEach(aid => emit(bySess[aid]))" in js)
check("every visible list goes through boss-first (onlyVisible + pinned bucket)",
      "const onlyVisible = list => _bossFirstList(list.filter" in js
      and js.count("sessions: _bossFirstList(pinGroup)") == 2)
# Regression (operator 2026-12-26: "janitor is below architect but appear
# above..in pinned"): _bossFirstList gated its map on orgRank, which excludes
# kind:"session" agents — a system-session boss (Architect) was invisible, so
# its report (Janitor) stayed above it in Pinned. Every listed session must
# count as a potential ancestor; orgRank must not gate the map.
check("boss-first map is NOT gated on orgRank (system-session bosses count)",
      "if (orgRank[s.id] !== undefined) bySess[s.id] = s;" not in js
      and "list.forEach(s => { bySess[s.id] = s; });" in js)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
