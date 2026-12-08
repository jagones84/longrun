#!/usr/bin/env python3
"""a5ed1dab5ed2 — the git graph repaints in place and keeps its controls wired

WHY: the graph repaints itself every 30 seconds by replacing the graph section's
body (`_gitUpdateGraphBody`); the replacement threw away every event handler
`_gitWire` had attached to the old nodes, so the "load 40 more commits" button —
and every commit row, WIP card and tag button — went DEAD after the first tick
that changed the data (operator, 2026-12-08: "load more doesnt work"). The repaint
must re-wire the same pair `_gitRender` uses, and `gitLoadMore` must dedupe the
page it appends (HEAD advances between pages, so `skip=drawn` can land inside
already-drawn commits — a plain concat repeats rows and drops others).

Run: python3 tests/acceptance/a5ed1dab5ed2_the_git_graph_repaints_in_place_and_keeps_its_controls_wired.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


with open(os.path.join(REPO, "webui", "assets", "app", "20-git.js"),
          encoding="utf-8") as f:
    UI = f.read()

# --- 1. the in-place repaint re-wires the graph's controls --------------------
# The slice ends at the NEXT function (`_gitWire`), so it contains ONLY the repaint
# body — a wider slice would include `_gitRender`'s own wiring and pass without the fix.
_paint = UI[UI.find("function _gitUpdateGraphBody"):
            UI.find("function _gitWire")]
check("ui: the in-place repaint re-wires the graph's controls",
      "_gitWire(p);" in _paint and "_gitWireReview(p);" in _paint,
      "the repaint must call the SAME pair _gitRender uses")
check("ui: the repaint names why the re-wire exists (operator report)",
      "load more doesnt work" in _paint)
# The re-wire must sit AFTER the paint (a handler attached to a node that does not
# exist yet is a no-op), and the scroll anchor must survive it.
paint_body = _paint[_paint.find("body.innerHTML"):]
check("ui: the re-wire runs after the paint, before the anchor is restored",
      paint_body.index("_gitWire(p);") < paint_body.index("anchorSha && scrollHost"))

# --- 2. the next page dedupes what is already drawn ---------------------------
_lm = UI[UI.find("async function gitLoadMore"):
         UI.find("/* ── render")]
check("ui: `gitLoadMore` appends only commits not already drawn",
      "const seen = new Set((g.log.commits || []).map(c => c && c.sha));" in _lm
      and "const fresh = page.filter(c => c && c.sha && !seen.has(c.sha));" in _lm
      and "(g.log.commits || []).concat(fresh);" in _lm)
check("ui: `gitLoadMore` still re-reads `more` from the server, never assumes it",
      "g.log.more = !!(d && d.more);" in _lm)

# --- 3. the existing paging contract stays intact ------------------------------
check("ui: the footer button keeps its selector, data attribute and wiring",
      'class="git-more" data-git-more="' in UI
      and 'wire("[data-git-more]", repo => gitLoadMore(repo));' in UI)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
