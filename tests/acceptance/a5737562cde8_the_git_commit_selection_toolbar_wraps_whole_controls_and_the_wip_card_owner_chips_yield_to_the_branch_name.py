#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the git commit-selection toolbar wraps whole controls and the wip card owner chips yield to the) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""a5737562cde8 — the git commit-selection toolbar wraps whole controls and the wip card owner chips yield to the branch name

Operator, 2026-12-25, one phone screenshot (390 px) of the Source Control panel,
verbatim: *"Please examine the provided image and address the poor graphical
quality displayed. Additionally, identify and resolve any other potential visual
inconsistencies…"*. Two defects were visible in that render:

  1. The commit-selection toolbar (`.gitsc .gitmsel`) had NO `flex-wrap`, so its
     six items were crushed onto ONE row and the TEXT broke instead of the row —
     `1 commit selected` read three lines, `✨ AI Review` and the model button two,
     and `Review` clipped once the panel fell under ~340 px.
  2. The WIP card read `WIP e…` — the branch name gone — while the two SECONDARY
     chips stayed whole and the card ran past the panel's right edge. Every chip
     had the same shrink weight, but the owner chip could not shrink at all
     (`min-width: auto` ⇒ min-content), so the branch collapsed to its ellipsis
     while the owner + lifecycle chips pushed the box out of the row.

Measured on the real render (208 px panel = the operator's `sf_zoom=1.45`):
  BEFORE  the toolbar's six items on one row (label 3 lines, `Review` clipped);
          WIP branch chip 24/112 px, row overflow 25–45 px, box overflow 30–50 px
  AFTER   the toolbar wraps whole controls (each item ONE line, nothing clipped);
          WIP branch chip keeps its width, both overflows 0

Deterministic and offline: reads app.css as text and asserts the CSS CONTRACT
(the same style the sibling app.css pins use). No browser, no server, no model.
Run: python3 tests/acceptance/a5737562cde8_the_git_commit_selection_toolbar_wraps_whole_controls_and_the_wip_card_owner_chips_yield_to_the_branch_name.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CSS = open(os.path.join(REPO, "webui", "assets", "app.css"), encoding="utf-8").read()

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def rule(selector):
    """The FIRST `{...}` body of `selector` (a flat CSS rule, no nesting)."""
    m = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", CSS)
    return m.group(1) if m else ""


def phone(marker):
    """The `@media (max-width: 640px)` block whose body targets `marker`.

    app.css has MANY 640 px blocks; the graph-row ones are identified by their
    CONTENT (balanced-brace scan), never by the media header alone — the same
    extractor the sibling WIP-card pin settled on.
    """
    head = "@media (max-width: 640px) {"
    i = 0
    while True:
        i = CSS.find(head, i)
        if i < 0:
            return ""
        depth, j = 1, i + len(head)
        while j < len(CSS) and depth:
            if CSS[j] == "{":
                depth += 1
            elif CSS[j] == "}":
                depth -= 1
            j += 1
        body = CSS[i + len(head):j - 1]
        if marker in body:
            return body
        i = j


# ---- A. The toolbar wraps whole controls, its copy never breaks mid-word ----
_bar = rule(".gitsc .gitmsel")
check("A0 the toolbar rule exists (the pin is not vacuous)", bool(_bar),
      _bar.strip()[:60])
# NOTE: two `.gitsc .gitmsel` rules exist (the base box + the 2026-12-25 wrap
# rule), so `rule()` would return only the FIRST — the declaration is asserted in
# ANY rule that carries this exact selector.
check("A1 the bar WRAPS whole controls instead of crushing them onto one row",
      re.search(r"\.gitsc \.gitmsel \{[^}]*flex-wrap: wrap", CSS) is not None,
      _bar.strip()[:120])
check("A2 a control's copy never breaks mid-word (the `1 commit / selected` defect)",
      ".gitsc .gitmsel:not(.gitmsel-hint) > * { white-space: nowrap; }" in CSS)
check("A3 the icon buttons keep their size instead of being crushed",
      ".gitsc .gitmsel .gita { flex: 0 0 auto; }" in CSS)
# the quiet hint bar stays a hint: transparent and OUT of the sticky flow
_hint = rule(".gitsc .gitmsel-hint")
check("A4 the hint variant is untouched — transparent, not sticky",
      "background: transparent" in _hint and "position: static" in _hint,
      _hint.strip()[:80])

# ---- B. The WIP card owner + lifecycle chips YIELD to the branch name -------
_ph = phone("gitwcbox")
check("B0 the WIP-card phone media block was found (the pin is not vacuous)",
      bool(_ph), "%d chars" % len(_ph))
_owner = re.search(r"\.gitsc \.git-graph > \.gitgrow\.gitwc \.gitwc-owner \{[^}]*\}",
                   _ph)
_obody = _owner.group(0) if _owner else ""
check("B1 the owner chip CAN shrink (`min-width: 0`, not the default `auto`)",
      "min-width: 0" in _obody, _obody.strip()[:120])
check("B2 ...and ellipsizes, so it never paints past the card",
      "overflow: hidden" in _obody and "text-overflow: ellipsis" in _obody,
      _obody.strip()[:140])
check("B3 the owner yields FIRST — a heavier shrink weight than the branch chip",
      re.search(r"flex: 0 100 auto", _obody) is not None, _obody.strip()[:120])
check("B4 the lifecycle chip yields with it",
      re.search(r"\.gitsc \.git-graph > \.gitgrow\.gitwc \.gitwc-life \{[^}]*flex: 0 100 auto",
                _ph) is not None)
# the fix must NOT hide a chip to make room — the tree still says whose it is
check("B5 no WIP-card chip is hidden on a phone (nothing removed to fit)",
      re.search(r"\.gitwc-owner \{[^}]*display: none", _ph) is None
      and re.search(r"\.gitwc-life \{[^}]*display: none", _ph) is None)
# the branch chip itself keeps a real shrink path (it is the card's reason to exist).
# The chip's shrink rule lives in the REF-CHIP 640 block, not the WIP-card one, so
# the declaration is asserted across the sheet, not inside `_ph`.
check("B6 the branch chip may still shrink, never re-expands the row",
      re.search(r"\.gitsc \.git-graph > \.gitgrow \.gitref \{[^}]*flex: 0 1 auto",
                CSS) is not None)

print()
if not all(RESULTS):
    print("%d/%d FAILED" % (len(RESULTS) - sum(RESULTS), len(RESULTS)))
    sys.exit(1)
print("%d/%d PASS" % (len(RESULTS), len(RESULTS)))
