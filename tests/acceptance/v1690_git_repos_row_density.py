#!/usr/bin/env python3
"""v1690 — the Repositories rows are DENSE and READABLE at any width.

Operator (2026-12-06, screenshot of the Git panel): *"molto disordinato la grafica
davvero ordina perfavore e un casino. devi giustificare meglio i testi, i bottoni
sono troppo grandi e leva i frames e mettili piu vicini cosi risparmi spazio
orizozntale e quando width decresce si deve lo stesso vedere tutto"*.

What the panel did wrong, measured in the stylesheet:
  * the three per-row controls inherited `button.ghost` (`border: 1px solid`) plus
    6/11 padding, so every row carried three boxed buttons;
  * the `worktree` / `nested` tag was a bordered chip;
  * the row was 24px tall with an 8px gap, so one checkout cost vertical space it
    did not need;
  * on a narrow panel the branch was CUT (`text-overflow: ellipsis`,
    `max-width: 62%`), which hides exactly the part that tells worktrees apart.

Pins (deterministic, stylesheet only — no browser, no server):
  * `.gitrepo-add`, `.gitrepo-cmp`, `.gitrepo-cmpbr` declare `border: 0` and no
    padding box, and are at most 20px tall;
  * `.gitrepo-tag` declares `border: 0`;
  * `.gitrepo` is at most 21px tall;
  * the narrow-width rule for `.gitrepo-br` has NO `text-overflow: ellipsis` and
    NO `max-width: 62%`, and wraps (`overflow-wrap: anywhere`);
  * the branch keeps `font-family: var(--mono)` and the name keeps `font-weight:
    600` (the typographic hierarchy the operator asked to justify better).

Run: python3 tests/acceptance/v1690_git_repos_row_density.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CSS = os.path.join(REPO, "webui", "assets", "app.css")

FAILS = []


def check(name, cond, detail=""):
    if cond:
        print("ok   %s" % name)
    else:
        print("FAIL %s  %s" % (name, detail))
        FAILS.append(name)


with open(CSS, encoding="utf-8") as f:
    css = f.read()


def block(selector):
    """The FIRST rule body for `selector` (the panel's own declarations)."""
    m = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", css)
    return m.group(1) if m else ""


# the three per-row controls: no frame, no padding box, small hit area
for sel in (".gitsc .gitrepo-add", ".gitsc .gitrepo-cmp", ".gitsc .gitrepo-cmpbr"):
    body = block(sel)
    check("%s exists" % sel, bool(body))
    check("%s carries no frame" % sel, re.search(r"border:\s*0", body) is not None,
          body.replace("\n", " ")[:120])
    h = re.search(r"height:\s*(\d+)px", body)
    check("%s is at most 20px tall" % sel, bool(h) and int(h.group(1)) <= 20,
          "height=%s" % (h.group(1) if h else "missing"))

# the tag is a label, not a chip
tag = block(".gitsc .gitrepo-tag")
check("the worktree tag has no frame", re.search(r"border:\s*0", tag) is not None,
      tag.replace("\n", " ")[:120])

# the row itself is denser
row = block(".gitsc .gitrepo")
mh = re.search(r"min-height:\s*(\d+)px", row)
check("the row is at most 21px tall", bool(mh) and int(mh.group(1)) <= 21,
      "min-height=%s" % (mh.group(1) if mh else "missing"))

# the narrow-width branch rule must WRAP, never cut
narrow = re.search(r"@media[^{]*\{[\s\S]*?\.gitsc \.gitrepo-br\s*\{([^}]*)\}", css)
check("the narrow-width branch rule exists", narrow is not None)
if narrow:
    nb = narrow.group(1)
    check("the branch is never ellipsised", "text-overflow" not in nb,
          nb.replace("\n", " ")[:140])
    check("the branch is not clamped to 62%", "62%" not in nb,
          nb.replace("\n", " ")[:140])
    check("the branch wraps instead of scrolling", "overflow-wrap: anywhere" in nb,
          nb.replace("\n", " ")[:140])

# the typographic hierarchy the operator asked to justify
br = block(".gitsc .gitrepo-br")
check("the branch keeps its mono face", "var(--mono)" in br, br.replace("\n", " ")[:120])
name = block(".gitsc .gitrepo-name")
check("the name keeps its weight", "font-weight: 600" in name, name.replace("\n", " ")[:120])

# the COLUMN ORDER: one fixed right-hand group, never a ragged middle
tag_order = re.search(r"(?:^|[\s;])order:\s*(\d+)", block(".gitsc .gitrepo-tag"))
br_order = re.search(r"(?:^|[\s;])order:\s*(\d+)", block(".gitsc .gitrepo-br"))
check("the tag is ordered before the branch",
      bool(tag_order) and bool(br_order) and int(tag_order.group(1)) < int(br_order.group(1)),
      "tag=%s branch=%s" % (tag_order.group(1) if tag_order else "?",
                            br_order.group(1) if br_order else "?"))
brk = re.search(r'\.gitsc \.gitrepo::after \{ content: ""; order: (\d+);', css)
check("the narrow break lands before the right-hand group",
      bool(brk) and bool(tag_order) and int(brk.group(1)) < int(tag_order.group(1)),
      "break=%s tag=%s" % (brk.group(1) if brk else "?",
                           tag_order.group(1) if tag_order else "?"))
check("no stale order overrides in the narrow rule",
      not re.search(r"\.gitsc \.gitrepo-(tag|ab|br) \{ order: 1[012];", css),
      "the old order:10/11/12 still fights the column anatomy")

if FAILS:
    print("\n%d FAILED: %s" % (len(FAILS), ", ".join(FAILS)))
    sys.exit(1)
print("\nv1690 OK")
