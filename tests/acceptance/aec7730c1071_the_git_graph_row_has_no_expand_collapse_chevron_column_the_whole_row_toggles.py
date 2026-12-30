#!/usr/bin/env python3
"""aec7730c1071 — the git graph row has no expand/collapse chevron column; the whole row toggles

WHY (operator, 2026-12-31): *"anche le frecce di expand collapse le rimuoverei da
GRAPH occupano spazio orizzontale (la loro funzione rimane ovviamente basta
cliccare sul nodo per espanderlo come ora)"* — the `▸`/`▾` column was a fixed
9px lane sitting before every row's own lane SVG, so it stole horizontal room
from every commit, day header and WIP row. The toggle never lived in that span:
the row is `role="button"` + `aria-expanded` with its own click/key handler, so
deleting the span removes zero function and reclaims the width.

Contract:
  A) no `.gitgchev` span is emitted by any of the three graph row builders, and
     no `.gitgchev` rule survives in the stylesheet;
  B) the row keeps `role="button"` + `aria-expanded` (the ONE toggle surface);
  C) the expanded commit's lane gutter keeps the row's arithmetic — 4px row
     padding + the row gap — so the lanes stay continuous with no chevron.

Deterministic, offline: static pins on the WebUI sources.
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:240]) if detail and not ok else ""))


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


GIT = read("webui", "assets", "app", "20-git.js")
CSS = read("webui", "assets", "app.css")

# --- A: the chevron column is gone --------------------------------------------
check("A1 no row builder emits a gitgchev span", "gitgchev" not in GIT)
check("A2 the stylesheet keeps no gitgchev rule", "gitgchev" not in CSS)
check("A3 the three builders still emit their row wrappers",
      'class="gitgday"' in GIT and '"gitgrow gitg2' in GIT and '"gitgrow gitwc' in GIT)

# --- B: the row itself is the toggle ------------------------------------------
check("B1 the commit row is a button carrying aria-expanded",
      'role="button" tabindex="0" aria-expanded=' in GIT)
check("B2 its click handler still opens and closes the commit's files",
      "row.onclick = ev =>" in GIT
      and "GIT_STATE.sha = null;" in GIT and "GIT_STATE.sha = sha;" in GIT
      and 'const toggle = async () => {' in GIT)

# --- C: the lane gutter keeps the row arithmetic ------------------------------
check("C1 the desktop lane gutter is 4px row padding + the desktop row gap",
      ".gitsc .gitcfiles.gitcfiles-lanes { box-sizing: border-box; padding-left: 12px; }" in CSS)
check("C2 the phone lane gutter is 4px row padding + the phone 5px row gap",
      ".gitsc .gitcfiles.gitcfiles-lanes { padding-left: 9px; }" in CSS)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
