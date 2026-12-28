#!/usr/bin/env python3
"""bc65cbc7ebf1 — a commit click in the Git graph must not move the view.

Operator (2026-12-21): clicking a commit in the graph made the view jump to
the commit's changes — *"si sposta visuale sui changes del pannello source,
non mi va"*. Root cause: the full panel render (`_gitRender`, the repaint a
commit click triggers) anchored on the SELECTED commit but never measured
that row's position before the repaint, so after `innerHTML` it fell back to
`scrollIntoView({block:"nearest"})` on the selected row — which drags every
scrollable ancestor and lands the operator on the expanded files block
instead of where they were.

Contract pinned here (text-level, deterministic, no browser):
  1. The render's scroll-anchor segment contains NO `scrollIntoView`.
  2. The scroller's position/anchor is captured BEFORE `p.innerHTML = html`.
  3. After the repaint the view is restored by measurement only: the
     scrollTop delta adjustment for the anchor row, plus a raw scrollTop
     restore when the anchor row is not on screen.
  4. The anchor row's viewport top is measured pre-repaint even when the
     anchor is the selected commit (the click case).
  5. The DELIBERATE scrollIntoView uses elsewhere in the panel (explicit
     "open the Changes/Review section" actions, not the graph click path)
     are untouched.
  6. The anchor is re-identified after the repaint by its SECTION plus ROW
     INDEX, with the sha kept as a guard (2026-12-28: a sha is NOT unique in
     the panel — the SAME commit is drawn as a to-sync row under Changes AND
     as its node in the Graph, so resolving by sha alone after the repaint
     could return the OTHER copy and slam the scroller — *"the view camera
     goes nuts"* when re-clicking a commit to close its files).

Run: python3 tests/acceptance/bc65cbc7ebf1_git_graph_commit_click_must_not_move_the_view_no_scrollintoview_in_the_panel_render_anchor_path_scroll_position_preserved_across_repaint.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

results = []


def check(name, cond, detail=""):
    results.append(bool(cond))
    print("%s %s%s" % ("PASS" if cond else "FAIL", name, (" :: " + detail) if detail else ""))


with open(os.path.join(REPO, "webui", "assets", "app", "20-git.js"), encoding="utf-8") as fh:
    GIT = fh.read()

SEG_START = "// A commit click re-renders the whole panel"
SEG_END = "// The AI review's instructions box lives across re-renders"
i0 = GIT.find(SEG_START)
i1 = GIT.find(SEG_END)
check("anchor segment found", 0 <= i0 < i1, "start=%d end=%d" % (i0, i1))
SEG = GIT[i0:i1] if 0 <= i0 < i1 else ""

check("1 no scrollIntoView call in the render anchor path", ".scrollIntoView(" not in SEG)

paint = SEG.find("p.innerHTML = html;")
check("2 repaint point found in segment", paint > 0)
pre = SEG[:paint] if paint > 0 else ""
check("2 scroller position captured before the repaint",
      "_gitScrollTop" in pre and ".scrollTop" in pre)
check("3 delta adjustment kept after the repaint", "scrollTop +=" in SEG[paint:] if paint > 0 else False)
check("3 raw scrollTop restored when the anchor is off-screen",
      "scrollTop = _gitScrollTop" in (SEG[paint:] if paint > 0 else ""))
check("4 selected row looked up before the repaint (click case measured)",
      "querySelector('.gitgrow[data-sha=\"" in pre and "_gitAnchorTop = " in pre)
post = SEG[paint:] if paint > 0 else ""
check("6 anchor captured by section + row index before the repaint",
      "_gitAnchorSec" in pre and "_gitAnchorIdx" in pre)
check("6 re-found by the same section row index after the repaint (sha as guard)",
      "_rows2[_gitAnchorIdx]" in post and "=== _gitAnchorSha" in post)
check("5 deliberate section-opener scrollIntoView uses remain",
      GIT.count("scrollIntoView") >= 2, "count=%d" % GIT.count("scrollIntoView"))

print("%d/%d checks" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
