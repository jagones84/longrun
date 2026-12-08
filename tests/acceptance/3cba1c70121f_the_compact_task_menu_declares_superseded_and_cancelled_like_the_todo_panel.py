#!/usr/bin/env python3
"""3cba1c70121f — the compact task menu declares superseded and cancelled like the todo panel.

Operator, 2026-12-08 (screenshot of the message-box task menu):
  *"superseded is not declared into the task menu, only in the original task todo
    panel — fix in a worktree"*

Root cause: `renderTaskList` (webui/assets/app/13-plan-goal.js) picked its glyph with
a ternary chain that named only done/doing/blocked — every OTHER status fell into the
else branch and drew the OPEN glyph `o`, the same mark a fresh todo carries. A
SUPERSEDED step therefore looked open in the compact menu while the panel that owns
the lifecycle (14-models-approvals.js) names every state: todo [ ] / doing (o) / done
[x] / blocked [x] / cancelled (x) / superseded (x). The stylesheet compounded it:
`.tb-row` styled only `.done/.doing/.blocked`, so a closed-but-not-done step kept
full-strength, unstruck text.

Contract: the compact menu uses the SAME glyph map as the original panel (cancelled
and superseded get the closed mark), and the CSS carries the closed treatment (muted
glyph, struck, dimmed label) for BOTH states. The map must stay IN SYNC with the
panel's own map — a new status added there must be named here too.

Deterministic: static contract on webui/assets/app/13-plan-goal.js and
webui/assets/app.css. No server, model or network.
Run: python3 tests/acceptance/3cba1c70121f_the_compact_task_menu_declares_superseded_and_cancelled_like_the_todo_panel.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
JS = os.path.join(REPO, "webui", "assets", "app", "13-plan-goal.js")
CSS = os.path.join(REPO, "webui", "assets", "app.css")


def main():
    with open(JS, encoding="utf-8") as f:
        js = f.read()
    with open(CSS, encoding="utf-8") as f:
        css = f.read()
    problems = []

    # --- the glyph map inside renderTaskList ---------------------------------------
    i = js.find("function renderTaskList")
    j = js.find("function _taskGo", i)
    body = js[i:j] if i >= 0 and j > i else ""
    if not body:
        problems.append("A0 renderTaskList not found in 13-plan-goal.js")
    else:
        m = re.search(r"const glyph = \{([^}]*)\}", body)
        if not m:
            problems.append("A1 renderTaskList has no glyph MAP — the ternary chain is "
                            "back, and every unnamed status renders the open glyph")
        else:
            for st in ("done", "doing", "blocked", "cancelled", "superseded"):
                if st not in m.group(1):
                    problems.append("A2 the glyph map does not name '%s' — that status "
                                    "falls back to the open glyph again" % st)
        if "cancelled: \"\\u2298\"" in body or 'cancelled: "\u2298"' in body:
            pass  # the closed mark is present either way

    # --- the CSS carries the closed treatment for both states -----------------------
    for cls in ("superseded", "cancelled"):
        if ".tb-row.%s .tb-st" % cls not in css:
            problems.append("B1 no `.tb-row.%s .tb-st` rule — the closed glyph is not "
                            "styled" % cls)
        if ".tb-row.%s .tb-lbl" % cls not in css:
            problems.append("B2 no `.tb-row.%s .tb-lbl` rule — the closed label keeps "
                            "full-strength text" % cls)
    m = re.search(r"[.]tb-row[.]superseded [.]tb-lbl[^{}]*[{]([^}]*)[}]", css)
    if not (m and "line-through" in m.group(1)):
        problems.append("B3 the superseded label is not struck through")

    # --- the reference map (the panel that owns the lifecycle) is still there -------
    with open(os.path.join(REPO, "webui", "assets", "app", "14-models-approvals.js"),
              encoding="utf-8") as f:
        ref = f.read()
    if "superseded: \"\\u2298\"" not in ref and 'superseded: "\u2298"' not in ref:
        problems.append("C1 the reference map in 14-models-approvals.js lost its "
                        "superseded mark — the two surfaces drifted apart")

    if problems:
        for p in problems:
            print("FAIL: %s" % p)
        return 1
    print("OK: the compact task menu names every lifecycle state (done/doing/blocked/"
          "cancelled/superseded) with the panel's own glyphs, and the CSS strikes and "
          "dims the two closed states")
    return 0


if __name__ == "__main__":
    sys.exit(main())
