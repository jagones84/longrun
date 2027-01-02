# PIN-LANE: quarantine (text-freeze) — source-text contract (The WIP card: its label stays attached on desktop, and it stays CENTRED on a phone.) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""The WIP card: its label stays attached on desktop, and it stays CENTRED on a phone.

Two operator reports, one surface (`_gitGraphWcRow` + `.gitwcbox`):

  * 2026-12-09 (*"non va bene lo spacing dei nomi dopo WIP"*): the card used ONE 8px
    `gap` for all five children (`WIP`, the branch chip, `N changed`, the owner chip,
    `⚠`), so `WIP` read as its own floating item instead of the label of the branch
    chip beside it. The pair is now TIGHT and the trailing groups keep their own air
    via `margin-left`.
  * 2026-12-09 (*"disc lines only in mobile"*): `@media (max-width:640px) .gitgrow`
    sets `align-items: flex-start` (right for a wrapping commit subject). The 32px WIP
    card then pinned to the TOP of its 44px lane row while `_gitGraphWcRow` draws the
    connector at `mid = 22px` — the dotted node met thin air and the lane read as a
    dashed/cut line. Desktop never showed it because that row is centred.

Deterministic and offline: reads app.css as text and asserts the CSS CONTRACT (the
same style the other app.css pins use). No browser, no server, no model.
Run: python3 tests/acceptance/52957435440e_the_wip_card_keeps_its_label_attached_on_desktop_and_centres_on_a_phone.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CSS = open(os.path.join(REPO, "webui", "assets", "app.css"), encoding="utf-8").read()

_fail = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (" :: " + str(detail) if detail else ""))
    if not ok:
        _fail.append(name)


def rule(selector):
    """The FIRST `{...}` body of `selector` (a flat CSS rule, no nesting)."""
    m = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", CSS)
    return m.group(1) if m else ""


def phone(marker="gitwcbox"):
    """The `@media (max-width: 640px)` block that carries the GRAPH-ROW rules.

    `app.css` has MANY 640px blocks (the transcript, the filter sheet, the source
    panel…) and the first one has nothing to do with the graph: matching only the
    media HEADER picked the transcript's block and the three graph checks went red
    against CSS that was in fact correct. The block is identified by its CONTENT.

    2026-12-09: the body is delimited by BALANCED BRACES, not by a `\\n  }`
    lookahead. The old terminator ended the block at the first closing brace that
    happened to sit on a two-space line, so adding ONE rule inside the block moved
    that point and the extractor returned a TRUNCATED body — the four checks below
    went red against CSS that was correct (a pin that breaks on an unrelated edit is
    the same defect this file already fixed once, at the top).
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
        # 2026-12-09: identify the block by what its RULES target, not by a
        # `.gitwc` SUBSTRING — the ref-chip block names `.gitwc-label` in one
        # rule, and the WIP-CARD block (`.gitwcbox`, the rules the checks below
        # read) lives in the NEXT media block. The substring picked the wrong
        # block and B1/B2/D1/D3 went red against CSS that was correct. The
        # marker is a PARAMETER: the ref-chip block (`.gitgsub`, E2) is found
        # with the same extractor, never re-implemented.
        if marker in body:
            return body
        i = j


# ---- A: the label is ATTACHED to the chip it names --------------------------
_box = rule(".gitsc .gitwcbox")
_gap = re.search(r"gap:\s*(\d+)px", _box)
check("A0 the card rule exists (the pin is not vacuous)", bool(_box), _box.strip()[:60])
check("A1 the card has a TIGHT gap, not the old uniform 8px",
      bool(_gap) and int(_gap.group(1)) <= 4, _gap.group(0) if _gap else "no gap")

# 2026-12-09: the trailing-group rule now lists THREE selectors (`.gitgmeta`,
# `.gitwc-owner`, and the new `.gitwc-life` branch-life chip). The INTENT is unchanged —
# the trailing GROUPS get `margin-left` — so the match reads the whole selector list
# (up to the body brace) and only requires `.gitwc-owner` to be among them, instead of
# hard-coding a two-selector list that a legitimate new group breaks.
_msel = re.search(r"((?:\.gitsc \.gitwcbox > \.gitwc?[a-z-]+,\s*)+\.gitsc \.gitwcbox "
                  r"> \.gitwc-[a-z-]+)\s*\{([^}]*)\}", CSS)
_mbody = _msel.group(2) if _msel else ""
check("A2 the trailing GROUPS get their own air (margin-left), not the label",
      bool(_msel) and ".gitwc-owner" in (_msel.group(1) if _msel else "")
      and "margin-left" in _mbody,
      (_mbody.strip() if _msel else "rule missing"))

# The rhythm must be TWO steps: tight inside the label pair, wider between groups.
check("A3 the gap is SMALLER than the group margin (two distinct rhythms)",
      bool(_gap) and bool(re.search(r"margin-left:\s*(\d+)px", _mbody))
      and int(_gap.group(1)) < int(re.search(r"margin-left:\s*(\d+)px",
                                              _mbody or "margin-left: 0px").group(1)))

# ---- B: the card stays CENTRED inside its lane row on a phone --------------
_ph = phone()
check("B0 the phone media block was found (the pin is not vacuous)", bool(_ph),
      "%d chars" % len(_ph))
check("B1 the phone block still rags the ordinary graph rows to the top",
      re.search(r"\.gitsc \.gitgrow \{[^}]*align-items: flex-start", _ph) is not None,
      "the rule this fix must NOT break (it shares the body with padding: 4px)")
check("B2 the WIP row is centred again on a phone",
      re.search(r"\.gitsc \.git-graph > \.gitgrow\.gitwc \{ align-items: center", _ph)
      is not None,
      "without this the 32px card pins to the top of the 44px row and the "
      "connector at mid=22px misses it")

# ---- C: the lane geometry is unchanged (the fix must not move the node) ----
JS = open(os.path.join(REPO, "webui", "assets", "app", "20-git.js"), encoding="utf-8").read()
check("C1 the connector is still drawn at the row's MIDDLE (mid = h / 2)",
      re.search(r"const h = _GIT_ROW_H, mid = h / 2", JS) is not None)
check("C2 the WIP row keeps the 44px LANE FLOOR (no seam; 2026-12-31: a floor, not an "
      "exact height — the wrap mode may grow the row, the lane still spans it)",
      re.search(r"\.gitsc \.git-graph > \.gitgrow\.gitwc \{ height: auto; min-height: 44px; \}", CSS)
      is not None)

# ---- D: a phone tightens the groups WITHOUT hiding the owner --------------
check("D1 the phone block narrows the card gap further",
      re.search(r"\.gitsc \.gitwcbox \{ gap: \d+px; \}", _ph) is not None)
check("D2 ...and the owner chip is NEVER hidden on a phone (the tree still says whose)",
      re.search(r"\.gitwc-owner \{[^}]*display: none", _ph) is None)
check("D3 the phone group margin still exists (the rhythm survives the narrowing)",
      re.search(r"\.gitsc \.gitwcbox > \.gitgmeta,[^{}]*\{ margin-left: \d+px", _ph)
      is not None)

# ---- E: the LABEL itself never stretches (the second operator report) -----
# 2026-12-09 (operator, second phone screenshot: *"ancora sbagliati entrambi"*): the
# label is `<span class="gitgsub gitwc-label">WIP</span>` — it carries the SUBJECT
# class, so the phone rule `.gitgsub { flex: 1 1 25%; min-width: 33% }` stretched the
# WORD "WIP" to a third of the card. The gap was never the visible problem: an
# invisible 33%-wide label pushed the branch chip away. Tightening the box gap could
# not fix it, which is exactly why the first attempt changed nothing on screen.
check("E1 the WIP label hugs its own text (it does NOT inherit the subject's flex)",
      re.search(r"\.gitgrow\.gitwc \.gitwc-label \{[^}]*flex: 0 0 auto", _ph) is not None,
      "without this the phone subject rule stretches the word WIP to min-width: 33%")
# 2026-12-26: the subject rule itself changed (flex: 1 1 auto, wraps whole) — the
# label override must still win over IT. 2026-12-31: the subject rule is the graph's
# BASE rule now (the wrap is the default at every width, not a phone-only rule), so the
# label override is compared against where the rule actually lives.
check("E2 ...and that wins wherever the subject rule lives (the graph base block since "
      "2026-12-31)",
      re.search(r"\.gitsc \.gitgsub \{ flex: 1 1 auto; min-width: 0; white-space: normal;",
                CSS) is not None
      and re.search(r"\.gitgrow\.gitwc \.gitwc-label \{[^}]*flex: 0 0 auto", _ph) is not None,
      "the override's selector (.gitgrow.gitwc .gitwc-label) carries more classes than "
      "(.gitsc .git-graph > .gitgrow .gitgsub), so it wins the cascade")

# ---- F: every graph row carries the lane floor (the dashed-line cause) ----
# 2026-12-09 (operator, second phone screenshot: *"disc lines only in mobile"*): the
# lane SVG is 44px tall (`_GIT_ROW_H`) and the row CLIPS it. Only `.gitg2` and
# `.gitwc` forced that height, so a SHORTER row cut its own lane at the real bottom
# edge while the next row started 44px lower — a seam that reads as a dashed line.
# Desktop hid it (two-line rows); a phone renders single-line rows and exposed it.
# 2026-12-31: the shared height is the FLOOR (`min-height: 44px` + `height: auto`) and
# it applies at EVERY width, the wrap being the default — the invariant is unchanged.
_all_rows = re.search(r"\.gitsc \.git-graph > \.gitgrow \{ height: auto; min-height: 44px; \}", CSS)
check("F1 EVERY graph row carries the lane FLOOR (no row can clip its own lane)",
      _all_rows is not None,
      "the seam between a short row and the next one is the dashed line the operator saw")

# ---- G: any graph row may GROW — the SVG spans it (2026-12-26, every width 2026-12-31) ---
# 2026-12-26 (operator: *"show all data (compact text) without loosing
# information … many info may go newline if forced not seeable in squeezed
# layout"*): the 44px floor stays, but the row grows with its wrapped text. The lane
# invariant survives in its new form: the row's lane SVG is stretched to the
# row's full height (viewBox + preserveAspectRatio="none", the `gitcflanes`
# mechanism), so the drawing still spans the row exactly — no seam, no clip.
# 2026-12-26 (operator, same day: *"deformed shapes"*): the stretch lands
# on the lane CELL (`.gitgcell`) and the svg fills the cell; the NODE is out
# of the stretched svg entirely — it rides a fixed-geometry layer (`.gitgnode`)
# centred on the cell, so a dot/ring keeps its shape at any row height (pin
# 45385f4b55e8 holds that contract).
# 2026-12-31 (operator: *"They shall be equal"*): these rules are the graph's BASE
# rules, not phone-only — the wrap mode is the default at every width.
check("G1 at EVERY width a graph row may grow past the lane floor",
      re.search(r"\.gitsc \.git-graph > \.gitgrow \{ height: auto; min-height: 44px; \}", CSS)
      is not None)
# the generic rule alone LOSES the cascade: `.gitwc`/`.gitg2` rows carry their own
# floor rules at higher specificity (proven live 2026-12-26: rows stuck at 44px while
# their bodies measured 55–201px). The overrides must match that specificity.
check("G1b ...at the WIP/commit rows' own specificity, or the cascade keeps 44px",
      re.search(r"\.gitsc \.git-graph > \.gitgrow\.gitwc \{ height: auto; min-height: 44px; \}", CSS)
      is not None
      and re.search(r"\.gitsc \.git-graph > \.gitgrow\.gitg2 \{ height: auto; min-height: 44px; \}", CSS)
      is not None)
check("G2 ...and its lane CELL stretches to the row's full height, the lane SVG filling it",
      re.search(r"\.gitsc \.git-graph > \.gitgrow \.gitgcell \{ align-self: stretch; \}", CSS)
      is not None
      and re.search(r"\.gitsc \.git-graph > \.gitgrow \.gitgcell > \.gitg \{ height: 100%; \}", CSS)
      is not None)
check("G2b ...while the NODE layer is never stretched (fixed 44px, centred on the cell)",
      re.search(r"\.gitsc \.gitgnode \{ position: absolute; left: 0; top: 50%;", CSS)
      is not None)
check("G3 the three graph-row SVGs carry the stretch viewBox",
      JS.count('preserveAspectRatio="none"') >= 4 and 'viewBox="0 0 ' in JS,
      "day + commit + WIP rows, plus the pre-existing files gutter")
check("G4 the owner and lifecycle texts wrap WHOLE on a phone (no ellipsis)",
      re.search(r"\.gitwc-owner \{ flex: 0 1 auto; min-width: 0;", _ph) is not None
      and re.search(r"\.gitwc-life \{ flex: 0 1 auto; min-width: 0;", _ph) is not None
      and "overflow: visible" in _ph)
check("G5 the lifecycle chip drops a who the owner chip already printed",
      "function _gitLcWhoDup(" in JS
      and "_gitLifecycleChip(wc.lifecycle, _gitLcWhoDup(wc))" in JS)

print()
if _fail:
    print("%d/%d FAILED" % (len(_fail), len(_fail) + 23))
    sys.exit(1)
print("23/23 PASS")
