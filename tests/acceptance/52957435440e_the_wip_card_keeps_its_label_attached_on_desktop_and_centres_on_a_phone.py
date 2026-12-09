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


def phone():
    """The `@media (max-width: 640px)` block that carries the GRAPH-ROW rules.

    `app.css` has MANY 640px blocks (the transcript, the filter sheet, the source
    panel…) and the first one has nothing to do with the graph: matching only the
    media HEADER picked the transcript's block and the three graph checks went red
    against CSS that was in fact correct. The block is identified by its CONTENT.
    """
    for m in re.finditer(r"@media \(max-width: 640px\) \{(.*?)\n  \}", CSS, re.S):
        if ".gitwc" in m.group(1):
            return m.group(1)
    return ""


# ---- A: the label is ATTACHED to the chip it names --------------------------
_box = rule(".gitsc .gitwcbox")
_gap = re.search(r"gap:\s*(\d+)px", _box)
check("A0 the card rule exists (the pin is not vacuous)", bool(_box), _box.strip()[:60])
check("A1 the card has a TIGHT gap, not the old uniform 8px",
      bool(_gap) and int(_gap.group(1)) <= 4, _gap.group(0) if _gap else "no gap")

_margin = re.search(r"\.gitsc \.gitwcbox > \.gitgmeta,\s*\n?\s*"
                    r"\.gitsc \.gitwcbox > \.gitwc-owner \{([^}]*)\}", CSS)
check("A2 the trailing GROUPS get their own air (margin-left), not the label",
      bool(_margin) and "margin-left" in (_margin.group(1) if _margin else ""),
      (_margin.group(1).strip() if _margin else "rule missing"))

# The rhythm must be TWO steps: tight inside the label pair, wider between groups.
check("A3 the gap is SMALLER than the group margin (two distinct rhythms)",
      bool(_gap) and bool(re.search(r"margin-left:\s*(\d+)px", _margin.group(1) if _margin else ""))
      and int(_gap.group(1)) < int(re.search(r"margin-left:\s*(\d+)px",
                                              _margin.group(1) if _margin else "margin-left: 0px").group(1)))

# ---- B: the card stays CENTRED inside its lane row on a phone --------------
_ph = phone()
check("B0 the phone media block was found (the pin is not vacuous)", bool(_ph),
      "%d chars" % len(_ph))
check("B1 the phone block still rags the ordinary graph rows to the top",
      re.search(r"\.gitsc \.gitgrow \{[^}]*align-items: flex-start", _ph) is not None,
      "the rule this fix must NOT break")
check("B2 the WIP row is centred again on a phone",
      re.search(r"\.gitsc \.git-graph > \.gitgrow\.gitwc \{[^}]*align-items: center", _ph)
      is not None,
      "without this the 32px card pins to the top of the 44px row and the "
      "connector at mid=22px misses it")

# ---- C: the lane geometry is unchanged (the fix must not move the node) ----
JS = open(os.path.join(REPO, "webui", "assets", "app", "20-git.js"), encoding="utf-8").read()
check("C1 the connector is still drawn at the row's MIDDLE (mid = h / 2)",
      re.search(r"const h = _GIT_ROW_H, mid = h / 2", JS) is not None)
check("C2 the WIP row is still EXACTLY the lane height (44px, no seam)",
      re.search(r"\.gitsc \.git-graph > \.gitgrow\.gitwc \{ height: 44px; \}", CSS)
      is not None)

# ---- D: a phone tightens the groups WITHOUT hiding the owner --------------
check("D1 the phone block narrows the card gap further",
      re.search(r"\.gitsc \.gitwcbox \{ gap: \d+px; \}", _ph) is not None)
check("D2 ...and the owner chip is NEVER hidden on a phone (the tree still says whose)",
      re.search(r"\.gitwc-owner \{[^}]*display: none", _ph) is None)
check("D3 the phone group margin still exists (the rhythm survives the narrowing)",
      re.search(r"\.gitsc \.gitwcbox > \.gitgmeta,\s*\n\s*\.gitsc \.gitwcbox > \.gitwc-owner "
                r"\{ margin-left: \d+px", _ph) is not None)

print()
if _fail:
    print("%d/%d FAILED" % (len(_fail), len(_fail) + 14))
    sys.exit(1)
print("14/14 PASS")
