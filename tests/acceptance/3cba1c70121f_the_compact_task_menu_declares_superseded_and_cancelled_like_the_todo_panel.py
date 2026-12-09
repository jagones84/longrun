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
2026-12-10 (operator: no squares, symbols only, one map for both): the two maps
were FOLDED into one — PLAN_MARK/PLAN_WHY in 13-plan-goal.js, read by both
renderTaskList AND taskTree. Stronger than sync: a second copy cannot drift
because it cannot exist. A1/A2/C1 below pin the single map, not the old copies.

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

    # --- the strip reads the SINGLE shared map (no local copy) ------------------
    # 2026-12-10: the local map was folded into PLAN_MARK — pin the read, not a copy.
    i = js.find("function renderTaskList")
    j = js.find("function _taskGo", i)
    body = js[i:j] if i >= 0 and j > i else ""
    if not body:
        problems.append("A0 renderTaskList not found in 13-plan-goal.js")
    else:
        if "PLAN_MARK[st]" not in body:
            problems.append("A1 renderTaskList does not read the shared PLAN_MARK — "
                            "a second map is back, and the two surfaces can drift again")
        for st in ("done", "doing", "blocked", "cancelled", "superseded"):
            if st not in js.split("const PLAN_MARK")[1].split("}")[0]:
                problems.append("A2 the shared map does not name '%s'" % st)
        if "const glyph = {" in body:
            problems.append("A3 a local glyph map is back inside renderTaskList — "
                            "the single map must be the only one")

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

    # --- the RH panel reads the same single map (no local copy) ------------------
    # 2026-12-10: both maps folded into PLAN_MARK — pin the shared read.
    with open(os.path.join(REPO, "webui", "assets", "app", "14-models-approvals.js"),
              encoding="utf-8") as f:
        ref = f.read()
    if "PLAN_MARK" not in ref:
        problems.append("C1 taskTree does not read the shared PLAN_MARK — the two "
                        "surfaces drifted apart")
    _seg = ref.split("function taskTree")[1].split("function ")[0] \
        if "function taskTree" in ref else ""
    if "todo: \"" in _seg or "{ todo:" in _seg:
        problems.append("C2 a local glyph copy is back inside taskTree — the single "
                        "map must be the only one")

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
