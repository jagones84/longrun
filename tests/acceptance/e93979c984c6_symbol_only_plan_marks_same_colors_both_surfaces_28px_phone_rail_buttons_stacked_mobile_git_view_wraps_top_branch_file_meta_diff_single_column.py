#!/usr/bin/env python3
"""e93979c984c6 — symbol marks, 28px phone rail, stacked mobile git.

WHY (operator 2026-12-10, three reports in one batch):
  1. No square checkboxes: the shared plan map is now symbol-only (todo ○,
     doing ●, done ✓, blocked !, cancelled/superseded ⊘) on BOTH the RH panel
     and the strip above the message box. The RH glyph lives in .tmark and wears
     the SAME status colours as the strip glyph (dim/warn/ok/err) — one meaning,
     one colour, both lists.
  2. Phone rail shrinks again: buttons 30→28px on the phone rail only (desktop
     keeps 30px; 28px clears the 24px target floor), top air 2→1px.
  3. Source Control at phone width stacks: top bar wraps with the branch picker
     on its own line, file-row meta drops under the name, compare diff goes one
     column. Desktop untouched.

Run: python3 tests/acceptance/e93979c984c6_symbol_only_plan_marks_same_colors_both_surfaces_28px_phone_rail_buttons_stacked_mobile_git_view_wraps_top_branch_file_meta_diff_single_column.py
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

# 1. symbol-only map, same colours both surfaces.
_m = re.search(r"const PLAN_MARK = (\{[^}]*\})", GOAL)
_map = _m.group(1) if _m else ""
check("shared map is symbol-only (no square boxes)",
      bool(_map) and "☐" not in _map and "◐" not in _map and "☑" not in _map
      and "○" in _map and "●" in _map and "✓" in _map)
check("RH rows read the shared symbols",
      "PLAN_MARK" in MODELS and 'mark[n.status] || "○"' in MODELS)
check("RH glyph has its own colour span",
      'class="tmark"' in MODELS and 'data-st="' in MODELS)
for _st, _tok in (("todo", "dim"), ("doing", "warn"), ("done", "ok"),
                  ("blocked", "err")):
    check("RH glyph %s wears --%s like the strip glyph" % (_st, _tok),
          ('.task[data-st="%s"] .tmark { color: var(--%s); }' % (_st, _tok))
          in APP_CSS)
check("RH glyph cancelled+superseded wear dim like the strip",
      '.task[data-st="cancelled"] .tmark, .task[data-st="superseded"] .tmark { color: var(--dim); }'
      in APP_CSS)
check("fallbacks never restore a box",
      '|| "☐"' not in GOAL and '|| "☐"' not in MODELS)

# 2. 28px phone rail buttons, desktop 30px.
check("desktop rail buttons stay 30px",
      "#toolsBar button { width: 30px; height: 30px;" in APP_CSS)
check("phone rail buttons drop to 28px",
      "#toolsBar button { width: 28px; height: 28px; }" in APP_CSS)
check("phone rail top air is 1px",
      "#toolsBar { padding-top: 1px; }" in APP_CSS)

# 3. stacked mobile git view.
_g = APP_CSS[APP_CSS.find("@media (max-width: 700px) {"):]
_g = _g[:1500]
check("git top bar wraps at low width",
      ".gitsc .git-top { flex-wrap: wrap;" in _g)
check("branch picker takes its own line",
      ".gitsc .git-branch { flex: 1 1 100%;" in _g)
# INTENT CHANGE 2026-12-31 (operator, phone screenshot: the Changes list ate the
# panel — three lines per changed file): the row does NOT stack its meta under the
# name any more. It stays ONE line at every width, the directory ellipsizing inline
# after the name. The pin now guards that one-line row (see d6eaf763c578).
check("file rows keep their meta on ONE line (phone too)",
      ".gitsc .gitrow { flex-wrap: wrap;" not in _g
      and ".gitsc .gitdir { flex: 1 1 100%;" not in _g
      and ".gitsc .gitname { flex: 0 1 auto; }" in _g
      and ".gitsc .gitdir { flex: 1 2 auto; }" in _g)
check("compare diff collapses to one column",
      ".diffhead, .diffrow { grid-template-columns: 1fr; }" in _g)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
