#!/usr/bin/env python3
"""638cfb8602c7 — the source-control lane palette gives every branch a distinct hue and
blue belongs to the trunk alone.

WHY (2026-12-18, operator looking at his own graph: *"TWO blue lines? … i want different
color for different identity"*): the twelve-hue branch palette held TWO blues — slot 0
`--br0 #58a6ff` (the trunk, reserved by `_gitLanes`) and slot 6 `--br6 #3fd8ff`, a second
cyan-blue 19° away at the same lightness. The 7th distinct branch landed on slot 6 and
painted a SECOND blue line beside the trunk, so two different branches looked identical.
The same palette also carried a teal (`--br10`) duplicating the mint of `--br3`.

A colour is an IDENTITY here: a branch's lane, its dot and its ref chip all read `--br<slot>`,
and `_gitLanes` hands out one slot per branch in first-seen order. So two DIFFERENT branches
must never get the same-looking colour, and BLUE is the trunk's alone.

Pinned:
  * both palettes (the `:root` dark one and the four light themes' one) define the SAME
    number of `--br` slots as `_GIT_COLORS`, every value a distinct hex;
  * exactly ONE slot per palette sits in the blue band (185°..255°) — the trunk `--br0`;
  * no two slots are near-duplicates (their hues differ by at least 14°), so a new branch
    never paints a colour already on screen;
  * every slot has its `.br-<i>` chip, `.gl-<i>` line and `.gd-<i>` dot class;
  * `_gitLanes` reserves slot 0 for the checkout's own branch, so no other lane can ever
    take the trunk's blue.

Deterministic, no server, no network, no model. Reads `webui/assets/app.css` and
`webui/assets/app/20-git.js`.
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CSS = os.path.join(REPO, "webui", "assets", "app.css")
GIT = os.path.join(REPO, "webui", "assets", "app", "20-git.js")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def _hue(hexcol):
    """Hue in degrees (0..360) of a `#rrggbb` colour."""
    r, g, b = (int(hexcol[i:i + 2], 16) / 255.0 for i in (1, 3, 5))
    mx, mn = max(r, g, b), min(r, g, b)
    d = mx - mn
    if d == 0:
        return 0.0
    if mx == r:
        h = (60 * ((g - b) / d)) % 360
    elif mx == g:
        h = 60 * ((b - r) / d) + 120
    else:
        h = 60 * ((r - g) / d) + 240
    return h


def _palettes(text):
    """The two `--brN` palettes, split by the ORDER they appear in the file: the `:root`
    dark one first, the shared light-theme re-point second (each declares all 12 slots)."""
    hits = [(m.start(), int(m.group(1)), m.group(2).lower())
            for m in re.finditer(r"--br(\d+)\s*:\s*(#[0-9a-fA-F]{6})", text)]
    mid = len(hits) // 2
    dark = {i: h for _, i, h in hits[:mid]}
    light = {i: h for _, i, h in hits[mid:]}
    return dark, light


css = _read(CSS)
git = _read(GIT)

dark, light = _palettes(css)

m = re.search(r"_GIT_COLORS\s*=\s*(\d+)", git)
n_colors = int(m.group(1)) if m else -1

check("css: `_GIT_COLORS` and the palette agree on the slot count",
      n_colors == 12 and sorted(dark) == list(range(12)) and sorted(light) == list(range(12)),
      "colors=%s dark=%s light=%s" % (n_colors, sorted(dark), sorted(light)))

for label, pal in (("dark", dark), ("light", light)):
    vals = list(pal.values())
    check("%s: every slot is a distinct colour (no two branches share one)" % label,
          len(set(vals)) == len(vals), str(vals))
    blues = sorted(i for i, h in pal.items()
                   if 185 <= _hue(h) <= 255)
    check("%s: BLUE is the trunk alone (one blue slot, `--br0`)" % label,
          blues == [0], "blue slots=%s" % blues)
    hues = sorted(_hue(h) for h in pal.values())
    gaps = [round(hues[i + 1] - hues[i], 1) for i in range(len(hues) - 1)]
    check("%s: no two slots are near-duplicates (>= 14 deg apart)" % label,
          min(gaps) >= 14, "min gap=%s gaps=%s" % (min(gaps), gaps))

have = all(
    (".br-%d { --brc: var(--br%d); }" % (i, i)) in css
    and (".gl-%d { stroke: var(--br%d); }" % (i, i)) in css
    and (".gd-%d { fill: var(--br%d); }" % (i, i)) in css
    for i in range(12))
check("css: every one of the twelve slots has its chip, line and dot class", have)

lanes = git[git.index("function _gitLanes"):git.index("function _gitGraphRow")]
check("js: `_gitLanes` reserves slot 0 for the checkout's own branch (the blue trunk)",
      "if (prim && nm === prim) return (order[nm] = 0);" in lanes
      and "reserve slot 0 for the trunk" in lanes)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
