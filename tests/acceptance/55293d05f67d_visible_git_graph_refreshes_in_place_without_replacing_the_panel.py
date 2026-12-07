#!/usr/bin/env python3
"""55293d05f67d — visible Git graph refreshes in place without replacing the panel.

WHY: Git history was only refreshed when the panel opened or a control was used.
Replacing the whole Git panel on a future poll would also reset its controls and
scroll position, so only the open graph body may be painted, and only on changed data.

Run: python3 tests/acceptance/55293d05f67d_visible_git_graph_refreshes_in_place_without_replacing_the_panel.py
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


with open(os.path.join(REPO, "webui", "assets", "app", "20-git.js"),
          encoding="utf-8") as f:
    UI = f.read()

check("the graph refresh has one bounded 30-second poll",
      "const _GIT_GRAPH_REFRESH_MS = 30000;" in UI
      and "setInterval(_gitGraphAutoTick, _GIT_GRAPH_REFRESH_MS)" in UI)

_tick_start = UI.find("async function _gitGraphAutoTick")
_tick_end = UI.find("\nfunction ", _tick_start + 10) if _tick_start >= 0 else -1
_tick = UI[_tick_start:_tick_end] if _tick_end > _tick_start else ""
check("polling skips hidden pages and closed Git panels",
      _tick and "document.visibilityState !== \"visible\"" in _tick
      and "!_gitOpen()" in _tick)

check("a failed background poll says the graph is stale and leaves its last data",
      _tick and "graph stale" in _tick
      and "showing last successful data" in _tick)

_paint_start = UI.find("function _gitUpdateGraphBody")
_next_function = re.search(r"\n(?:async )?function ", UI[_paint_start + 10:]) if _paint_start >= 0 else None
_paint_end = (_paint_start + 10 + _next_function.start()) if _next_function else -1
_paint = UI[_paint_start:_paint_end] if _paint_end > _paint_start else ""
check("an unchanged graph does not repaint",
      _paint and "if (stamp ===" in _paint and "return;" in _paint)

check("a changed graph replaces only the graph section body",
      _paint and '.gsec[data-git-sec="graph"] .gsec-b' in _paint
      and "innerHTML" in _paint and "_gitRender()" not in _paint)

check("the updater preserves the visible row anchor while painting",
      _paint and "getBoundingClientRect()" in _paint and "scrollTop" in _paint)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
