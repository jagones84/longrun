#!/usr/bin/env python3
"""03610ea643e2 — context breakdown stacks on narrow screens, no h-overflow.

Operator screenshot (mobile): the donut took ~60% of the width and the
bars/legend were cut off on the right. Backend math is untouched and already
pinned green (3051400a3313, 2168f824f2ea, 2af8ba12ac62: slices sum to total).
This pin locks only the LAYOUT:
  * at <=640px `.ctxsplit` becomes a column (donut above, bars below);
  * the donut svg is capped (max-width/min(120px,100%)) and never wider
    than its container;
  * `.ctxbd` is 100% wide with min-width:0;
  * `.bdbar .bl` shrinks and ellipsises; `b`/`.cn` min-widths shrink;
  * the panel itself does not overflow horizontally;
  * desktop rules are intact (row layout, 72px donut, 74px label).

Deterministic, no live server. Run:
  python3 tests/acceptance/03610ea643e2_context_breakdown_stacks_on_narrow_screens_without_horizontal_overflow.py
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


def _read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


css = _read("webui/assets/app.css")


def _media_block(css_text, needle="@media (max-width: 640px)"):
    """Return the first @media block containing a .ctxsplit rule, or ''."""
    for m in re.finditer(re.escape(needle) + r"\s*\{", css_text):
        start = m.end()
        depth = 1
        i = start
        while i < len(css_text) and depth:
            if css_text[i] == "{":
                depth += 1
            elif css_text[i] == "}":
                depth -= 1
            i += 1
        block = css_text[start:i - 1]
        if ".ctxsplit" in block:
            return block
    return ""


mob = _media_block(css)
check("a max-width:640px media block restacks .ctxsplit", bool(mob))
check("mobile .ctxsplit is a column",
      bool(re.search(r"\.ctxsplit\s*\{[^}]*flex-direction:\s*column", mob)))
check("mobile .ctxsplit spans the panel width (min-width:0 / width:100%)",
      bool(re.search(r"\.ctxsplit\s*\{[^}]*width:\s*100%", mob))
      and bool(re.search(r"\.ctxsplit\s*\{[^}]*min-width:\s*0", mob)))
check("mobile donut svg is capped at min(120px,100%) and never overflows",
      bool(re.search(r"\.ctxdonut\s+svg\s*\{[^}]*max-width:\s*min\(120px,\s*100%\)", mob))
      and bool(re.search(r"\.ctxdonut\s+svg\s*\{[^}]*height:\s*auto", mob)))
check("mobile donut wrapper is centred and bounded",
      bool(re.search(r"\.ctxsplit\s+\.ctxdonut\s*\{[^}]*align-self:\s*center", mob))
      and bool(re.search(r"\.ctxsplit\s+\.ctxdonut\s*\{[^}]*max-width:\s*100%", mob)))
check("mobile bars container is full-width with min-width:0",
      bool(re.search(r"\.ctxsplit\s+\.ctxbd\s*\{[^}]*width:\s*100%", mob))
      and bool(re.search(r"\.ctxsplit\s+\.ctxbd\s*\{[^}]*min-width:\s*0", mob)))
check("mobile bar label shrinks and ellipsises",
      bool(re.search(r"\.bdbar\s+\.bl\s*\{[^}]*flex:\s*0\s+1\s+52px", mob))
      and bool(re.search(r"\.bdbar\s+\.bl\s*\{[^}]*min-width:\s*0", mob))
      and bool(re.search(r"\.bdbar\s+\.bl\s*\{[^}]*text-overflow:\s*ellipsis", mob)))
check("mobile bar value/count min-widths shrink",
      bool(re.search(r"\.bdbar\s+b\s*\{[^}]*min-width:\s*24px", mob))
      and bool(re.search(r"\.bdbar\s+\.cn\s*\{[^}]*min-width:\s*28px", mob)))
check("mobile panel clips horizontal overflow",
      bool(re.search(r"#ctxCats\s*\{[^}]*overflow-x:\s*hidden", mob)))

# --- desktop rules intact (outside any media query) -------------------------
desk = re.sub(r"@media[^{]*\{(?:[^{}]|\{[^{}]*\})*\}", "", css)
check("desktop .ctxsplit stays a flex row",
      bool(re.search(r"\.ctxsplit\s*\{[^}]*display:\s*flex", desk))
      and "flex-direction: column" not in (re.search(r"\.ctxsplit\s*\{[^}]*\}", desk).group(0) if re.search(r"\.ctxsplit\s*\{[^}]*\}", desk) else ""))
check("desktop donut stays 72px",
      bool(re.search(r"\.ctxdonut\s+svg\s*\{[^}]*width:\s*72px", desk)))
check("desktop bar label stays 74px",
      bool(re.search(r"\.bdbar\s+\.bl\s*\{[^}]*width:\s*74px", desk)))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
