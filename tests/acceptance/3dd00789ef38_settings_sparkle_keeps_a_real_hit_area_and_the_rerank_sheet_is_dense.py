#!/usr/bin/env python3
"""3dd00789ef38 — a Settings sparkle keeps a real hit area, and the Re-ranker sheet is dense.

Operator, 2026-12-08, two screenshots of Settings:
  *"please fix invisible buttons into the subargens settings panel and the ranker model
    unit interface that's not much in the other ones it's a very not compact very space
    consuming"*

DEFECT A — the invisible control. The AI-draft (sparkle) is FRAMELESS by design:
`.gen-bar .gen-spark` sets `border: 0; background: transparent;` and a 24x24 box with
NO padding, holding a 15px SVG. But `#settingsWin button.ghost` — an ID selector,
specificity (1,1,1) against the sparkle's (0,2,0) — re-injected `padding: 4px 9px`.
With `box-sizing: border-box` those 18px of horizontal padding leave a 6px content box
for a 15px glyph: it is clipped to a sliver, so the control is there but unreadable.
Fix: a rule at (1,2,0) that restores `padding: 0` and raises the colour to `--txt` —
the same treatment the git panel already applies (`.gitsc .gen-bar .gen-spark`).

DEFECT B — the space. The merged Re-ranker sheet lives in the RIGHT column of a
`168px | 1fr` `.mx-row`, and its fields declared `min-width: 180px`, so two fields
could never share a line: five knobs became five stacked rows while every other panel
is dense. Fix: a grid scoped to `[data-for="rerank"]` whose fields may shrink.

Deterministic: static contract over webui/assets/app.css. No server, model, network.
Run: python3 tests/acceptance/3dd00789ef38_settings_sparkle_keeps_a_real_hit_area_and_the_rerank_sheet_is_dense.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CSS = os.path.join(REPO, "webui", "assets", "app.css")


def strip_comments(src):
    return re.sub(r"/\*.*?\*/", "", src, flags=re.S)


def body_of(src, selector):
    """Declarations of the FIRST rule listing `selector` (it may be one of a group).

    The stylesheet is already comment-free, so a selector occurrence is real. The
    opening `{` must be reached without crossing `;` or another brace (that skips a
    mention inside a value), and the body is read with a brace counter so a rule
    nested in `@media { ... }` works too.
    """
    pos = 0
    while True:
        i = src.find(selector, pos)
        if i < 0:
            return ""
        pos = i + 1
        j = i
        while j < len(src) and src[j] not in ";{}":
            j += 1
        if j >= len(src) or src[j] != "{":
            continue
        head = src[src.rfind("}", 0, i) + 1:j]
        if selector not in [p.strip() for p in head.split(",")]:
            continue
        depth, k = 0, j
        while k < len(src):
            if src[k] == "{":
                depth += 1
            elif src[k] == "}":
                depth -= 1
                if depth == 0:
                    return src[j + 1:k]
            k += 1
        return ""


def spec(sel):
    """(ids, classes+attributes+pseudo-classes) — enough to compare two selectors."""
    ids = len(re.findall(r"#[\w-]+", sel))
    cls = (len(re.findall(r"\.[\w-]+", sel))
           + len(re.findall(r"\[[^\]]+\]", sel))
           + len(re.findall(r":(?!:)[\w-]+", sel)))
    return (ids, cls)


def main():
    with open(CSS, encoding="utf-8") as f:
        src = strip_comments(f.read())
    problems = []

    # ---- A: the Settings sparkle keeps its geometry and a legible colour ----------
    spark_sel = "#settingsWin .gen-bar .gen-spark"
    spark = body_of(src, spark_sel)
    if not spark:
        problems.append("A1 no `%s` rule — the sparkle still inherits `padding: 4px 9px` "
                        "from `#settingsWin button.ghost`" % spark_sel)
    else:
        if "padding: 0" not in spark:
            problems.append("A1 the Settings sparkle still carries padding, so its 15px "
                            "glyph is clipped inside a 24px box")
        if "var(--txt)" not in spark:
            problems.append("A2 the Settings sparkle is not raised to `--txt`")
    if spec(spark_sel) <= spec("#settingsWin button.ghost"):
        problems.append("A3 `%s` does not OUTRANK `#settingsWin button.ghost`, so the "
                        "ghost padding would win again" % spark_sel)
    if "--dim" in spark:
        problems.append("A4 the Settings sparkle rule still paints the glyph `--dim`")

    # ---- B: the Re-ranker sheet is a dense, shrinkable grid ------------------------
    row_sel = '#swMain .setFormsHost[data-for="rerank"] .hrow'
    row = body_of(src, row_sel)
    if not row:
        problems.append("B1 no `%s` rule — the five re-ranker knobs still stack one per "
                        "row" % row_sel)
    else:
        if "grid" not in row:
            problems.append("B2 the re-ranker sheet is not a grid")
        if "auto-fit" not in row and "auto-fill" not in row:
            problems.append("B3 the re-ranker sheet does not auto-fit (a fixed column "
                            "count breaks on a narrow window)")
    field_sel = '#swMain .setFormsHost[data-for="rerank"] .hrow > div'
    field = body_of(src, field_sel)
    if not field:
        problems.append("B4 the re-ranker fields have no rule of their own, so the "
                        "generic `min-width: 180px` keeps them one per row")
    elif "min-width: 0" not in field:
        problems.append("B4 the re-ranker fields cannot shrink (no `min-width: 0`)")
    if spec(field_sel) <= spec("#swMain .set-merged .hrow > div"):
        problems.append("B5 the rerank field rule does not outrank the generic "
                        "merged-sheet rule")

    # ---- C: the fix is SCOPED — the other merged sheets keep their breathing layout --
    generic = body_of(src, "#swMain .set-merged .hrow > div")
    if "180px" not in generic:
        problems.append("C1 the generic merged sheet lost its 180px min-width: the fix "
                        "was supposed to be scoped to the re-ranker only")

    if problems:
        for p in problems:
            print("FAIL: %s" % p)
        return 1

    print("OK: the Settings sparkle has padding 0 and a legible colour above the ghost "
          "rule; the Re-ranker sheet is a scoped auto-fit grid whose fields may shrink, "
          "while every other merged sheet keeps its 180px breathing layout")
    return 0


if __name__ == "__main__":
    sys.exit(main())
