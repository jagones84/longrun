#!/usr/bin/env python3
"""78868714fd04 - an icon-only control is frameless at rest and keeps its hit area.

WHY (operator, phone screenshots 2026-12-31): "icon buttons across the panels sit in
bordered square frames that waste room - see the Changes row actions and panel
toolbars". The Orbit deck already reads that way (`.btn.ghost{border-color:transparent}`,
pinned by efcbae2aa223) and so do the SPA's own topbar icons; the panel controls were
the odd ones out, each paying a 1px box at rest.

The frame is dropped at REST only. The box, the size and the hit area are unchanged
(the a11y floor stays), and hover / keyboard focus paint the frame again, so nothing
becomes invisible or unreachable. A `button.ghost` that carries a TEXT label keeps its
frame - only glyph controls changed.

Run: python3 tests/acceptance/78868714fd04_icon_only_controls_are_frameless_at_rest_and_keep_their_hit_area.py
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


CSS = _read("webui/assets/app.css")

REST = re.search(r"\n  button\.ghost\.ed-ok, button\.ghost\.ed-no,([^}]*)", CSS)
HOVER = re.search(r"\n  button\.ghost\.ed-ok:hover, button\.ghost\.ed-no:hover,([^}]*)", CSS)

# --- A. the icon-only controls are frameless at rest -------------------------
check("A1 the rule exists and names the Changes row actions",
      REST is not None and "border-color: transparent" in REST.group(0),
      REST.group(0)[:200] if REST else "rule not found")
check("A2 it also covers the git row verbs and the panel toolbar glyphs",
      REST is not None and ".gitsc .gitrow .gita" in REST.group(1)
      and ".gitsc .gita.git-ic" in REST.group(1) and ".cs-tab" in REST.group(1),
      REST.group(1)[:200] if REST else "rule not found")

# --- B. the frame comes back on hover and on keyboard focus -----------------
check("B1 hover paints the frame again (the affordance is not deleted)",
      HOVER is not None and "border-color: var(--line-2)" in HOVER.group(0),
      HOVER.group(0)[:200] if HOVER else "rule not found")
check("B2b focus-visible is in the same rule",
      HOVER is not None and ".cs-tab:focus-visible" in HOVER.group(1)
      and "button.ghost.ed-ok:focus-visible" in HOVER.group(1),
      HOVER.group(1)[:200] if HOVER else "rule not found")

# --- C. hit areas and sizes are untouched -----------------------------------
check("C1 the Changes row verbs keep the 18px box",
      "#editsList .edmeta button.ghost { height: 18px; min-height: 18px;" in CSS)
check("C2 the git row verbs keep their 24px box (the a11y floor)",
      ".gitsc .gitrow .gita, #inspector .gitsc .gitrow .gita { width: 24px; height: 24px;"
      in CSS)
check("C3 the panel toolbar glyphs keep their 24px box",
      ".gitsc .gita.git-ic, #inspector .gitsc .gita.git-ic { width: 24px; height: 24px;"
      in CSS)
check("C4 the strip tabs keep their 24x24 box",
      ".cs-tab { display: inline-flex; align-items: center; justify-content: center; height: 24px; width: 24px;"
      in CSS)

# --- D. a TEXT ghost button keeps its frame (no blanket restyle) ------------
check("D1 the base ghost button still declares its frame",
      "button.ghost { background: transparent; border: 1px solid var(--line-2);" in CSS)
check("D2 the pressed strip tab still reads as pressed",
      '.cs-tab[aria-pressed="true"] { color: var(--txt); border-color: var(--line);' in CSS)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
