#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the finished/unread reset is always visible, and hide-remotes is a glyph.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""7089f0273e19 — the finished/unread reset is always visible, and hide-remotes is a glyph.

2026-12-03 (operator, two screenshots):
  * "i see no visible (mark all as read) for the left side panel run/finished panel if too
    many sessions are there. fix put on top the mark all as read" — the reset was appended
    at the END of the scrolling body, so with 23 unread rows it sat below the panel's 60vh
    fold. It is a HEAD control now: the head is outside the scrolling body.
  * "in source control panel hide remotes shall be a fameless icon as other icon in the
    webui" — the verb was a text `ghost` button with a frame; it is the same `.git-ic`
    glyph box the other graph-bar verbs use, its name in `aria-label` + `title`.

Locked here:
  A. one reset, in the head (`#runsMarkAll`), NAMED with the unread count, hidden at zero,
     and NO second copy appended by the body renderer;
  B. the panel is a column: head fixed, `.rp-body` the only scroller — so the head cannot
     scroll away whatever the count;
  C. the click clears every unread marker through the ONE `clearDone` door;
  D. `hide remotes` is `.gita.git-ic` carrying a drawn glyph, with the name in aria/title
     and no visible label text; the glyph exists in the panel's icon set.
Deterministic, no browser.
Run: python3 tests/acceptance/7089f0273e19_the_finished_panel_keeps_its_mark_all_read_in_the_head_at_any_count_and_hide_remotes_is_an_icon_control.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
with open(os.path.join(REPO, "webui", "index.html"), encoding="utf-8") as f:
    HTML = f.read()
with open(os.path.join(REPO, "webui", "assets", "app.css"), encoding="utf-8") as f:
    CSS = f.read()
with open(os.path.join(REPO, "webui", "assets", "app", "15-feed.js"), encoding="utf-8") as f:
    FEED = f.read()
with open(os.path.join(REPO, "webui", "assets", "app", "20-git.js"), encoding="utf-8") as f:
    GIT = f.read()

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


def between(src, start, end):
    a = src.find(start)
    if a < 0:
        return ""
    b = src.find(end, a + len(start))
    return src[a:] if b < 0 else src[a:b]


PANEL = between(HTML, '<div id="runsPanel"', '<div class="card rail-list"')
BODY = between(FEED, "function _renderRunsBody(running, unread)", "function _placeRunsPanel(")
RENDER = between(FEED, "function renderRuns()", "function _runsRow(")
WIRE = between(FEED, "function _wireRunsPanel()", "/* JAG-181:")
BAR = between(GIT, "function _gitGraphBar(repo, hiddenN)", "function _gitToggleRepo(")
ICONS = between(GIT, "function _gitIcon(name)", "function _gitRow(")

# --- A: ONE reset, in the head, and the body no longer carries one --------------
check("A1 the reset is a control of the panel HEAD (not of the scrolling body)",
      '<div class="rp-head"><b>Agents &amp; unread</b>' in PANEL
      and 'class="rp-mark" id="runsMarkAll"' in PANEL
      and PANEL.index('id="runsMarkAll"') < PANEL.index('class="rp-body"'), "")
check("A2 the body renderer no longer appends a second reset",
      'className = "rp-mark"' not in BODY and "rp-mark" not in BODY
      and "The body holds rows only" in BODY, BODY[-90:])
check("A3 it is hidden at zero unread and NAMED with the count (one truth with the bar)",
      'mk.hidden = d.unread.length === 0;' in RENDER
      and '"mark all " + d.unread.length + " finished session"' in RENDER
      and 'mk.setAttribute("aria-label", lbl);' in RENDER
      and "mk.title = lbl;" in RENDER, RENDER[:200])
check("A4 the click clears every marker through the ONE clearDone door",
      'Object.keys(doneSessions).forEach(clearDone);' in WIRE
      and WIRE.count("forEach(clearDone)") == 1
      and 'mk.onclick = e => {' in WIRE and "renderRuns();" in WIRE, WIRE[:200])

# --- B: the head can never scroll away -----------------------------------------
check("B1 the panel is a column with a fixed head and ONE scrolling body",
      ".runs-panel { position: fixed; z-index: 60; max-height: 60vh;" in CSS
      and "display: flex; flex-direction: column; overflow: hidden;" in CSS
      and ".rp-body { flex: 1 1 auto; min-height: 0; overflow-y: auto; }" in CSS, "")
check("B2 the head's title takes the slack, so the two controls stay pinned right",
      ".rp-head > b { flex: 1 1 auto; min-width: 0; overflow: hidden;" in CSS
      and ".rp-head .rp-x { background: none; border: 0; color: var(--dim);" in CSS
      and "margin-left: auto" not in between(CSS, ".rp-head .rp-x {", "}"), "")
check("B3 the reset keeps the head's text rhythm and can hide itself",
      ".rp-mark { padding: 3px 9px; cursor: pointer; background: transparent;" in CSS
      and "text-transform: none;" in CSS and ".rp-mark[hidden] { display: none; }" in CSS, "")

# --- C: hide remotes is a frameless glyph --------------------------------------
check("C1 the control is the shared `.git-ic` glyph box (no label text)",
      'class="ghost gita git-ic gitghiderem" data-git-hide-remotes="1"' in BAR
      and BAR.count(">hide remotes<") == 0 and "hide remotes</button>" not in BAR, BAR[-300:])
check("C2 the name it no longer prints lives in aria-label AND title",
      'aria-label="hide every remote-tracking ref from this graph"' in BAR
      and 'title="hide every remote-tracking ref (fetched tips) from this graph"' in BAR, "")
check("C3 the glyph is drawn in the panel's own icon set and rendered in the button",
      "remotes: '<circle cx=\"12\" cy=\"12\" r=\"8.2\"/>" in ICONS
      and '+ _gitIcon("remotes") + "</button>"' in BAR, "")
check("C4 the glyph is a real drawing (circle + slash), never an empty box",
      len(re.findall(r'<path d="[^"]+"', between(ICONS, "remotes: ", "};"))) >= 3
      and "M4.6 19.4 19.4 4.6" in ICONS, "")
# the icon-only box keeps its declared 24px hit area on the graph bar (the #inspector
# trap that once shipped an EMPTY box: `#inspector button.ghost` forces 4/9 padding).
check("C5 the icon box keeps its own 24x24 geometry inside the inspector",
      ".gitsc .gita.git-ic, #inspector .gitsc .gita.git-ic { width: 24px; height: 24px;" in CSS
      and ".gitsc .git-ic svg { width: 15px; height: 15px; flex: 0 0 auto; }" in CSS, "")

failed = [i for i, ok in enumerate(results) if not ok]
print("\n%d/%d checks passed" % (len(results) - len(failed), len(results)))
sys.exit(1 if failed else 0)
