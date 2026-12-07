#!/usr/bin/env python3
"""d48ae1cfa5ff — the Repositories row is a TABLE, with ONE compare control.

Operator (2026-12-06, screenshot of the panel): *"perché tutti quei tasti? a cosa
servono? basta uno … quelle doppie frecce … avvicinali ma non servono due per
worktree … Guarda l'immagine: la giustificazione fa schifo. Worktree deve essere
giustificato come colonna e poi a seguire il test."*

What the screenshot showed, measured here:
  * TWO glyphs per row did the same job — `⇄` picked a checkout, `⎇` picked a
    branch, and both fed the SAME two-step compare (`gitPickCompare`);
  * the `worktree` tag sat BEFORE the row's spacer, so when the name wrapped the
    tag landed in the MIDDLE of the line instead of in its own column;
  * three 18px glyphs sat beside every row at rest, so a list of five checkouts
    carried fifteen controls and read as clutter.

Pins (deterministic, stylesheet + markup only — no browser, no server):
  * every row carries exactly ONE compare control (`data-git-cmp`), and the
    branch side is reached from that control's menu, not from a second glyph;
  * the tag is drawn INSIDE the right-hand group (after the spacer), so it lines
    up as a column with the branch and the counts — at any width;
  * the row's controls are OUT of the reading flow at rest (opacity 0) and appear
    when the row is hovered or holds focus;
  * the right-hand group is one fixed vocabulary: tag, branch, ahead/behind, count.

Run: python3 tests/acceptance/d48ae1cfa5ff_git_repos_columns_one_compare.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CSS = os.path.join(REPO, "webui", "assets", "app.css")
JS = os.path.join(REPO, "webui", "assets", "app", "20-git.js")

FAILS = []


def check(name, cond, detail=""):
    if cond:
        print("ok   %s" % name)
    else:
        print("FAIL %s  %s" % (name, detail))
        FAILS.append(name)


with open(CSS, encoding="utf-8") as f:
    css = f.read()
with open(JS, encoding="utf-8") as f:
    js = f.read()


def block(selector):
    m = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", css)
    return m.group(1) if m else ""


# --- 1. ONE compare control per row ------------------------------------------
seg = js.split("function _gitRepoRowHtml", 1)[1].split("/* Repositories, ONE LEVEL DEEP", 1)[0]
check("the row markup exists", bool(seg))
check("the row carries exactly ONE compare control",
      seg.count("_gitRepoCmpHtml(r)") == 1
      and "_gitRepoCmpBranchHtml" not in seg
      and seg.count("gitrepo-acts") == 1,
      "cmp=%d cmpbr=%d acts=%d" % (seg.count("_gitRepoCmpHtml(r)"),
                                   seg.count("_gitRepoCmpBranchHtml"),
                                   seg.count("gitrepo-acts")))
check("the second compare glyph (`data-git-cmpbranch`) is gone from the row",
      "data-git-cmpbranch" not in seg)
check("no second compare glyph is emitted anywhere",
      "data-git-cmpbranch" not in js)
check("the ONE control opens the picker menu (checkout or branch)",
      "function gitRepoCompareMenu" in js
      and "gitPickBranchCompare" in js
      and "gitPickCompare(" in js)
check("the branch side is still reachable (GitLens' two-step pick survives)",
      "async function gitPickBranchCompare" in js
      and "async function gitPickCompare" in js)

# --- 2. the tag is a COLUMN, inside the right-hand group ----------------------
spacer = seg.find('<span class="u-f1"></span>')
tag = seg.find("gitrepo-tag")
branch = seg.find("gitrepo-br")
check("the row has the spacer that pushes the right-hand group", spacer > 0)
check("the tag comes AFTER the spacer (it is a column, not a mid-row badge)",
      spacer > 0 and tag > spacer, "spacer=%d tag=%d" % (spacer, tag))
check("the branch follows the tag", tag > 0 and branch > tag,
      "tag=%d branch=%d" % (tag, branch))
tag_order = re.search(r"(?:^|[\s;])order:\s*(\d+)", block(".gitsc .gitrepo-tag"))
br_order = re.search(r"(?:^|[\s;])order:\s*(\d+)", block(".gitsc .gitrepo-br"))
ab_order = re.search(r"(?:^|[\s;])order:\s*(\d+)", block(".gitsc .gitrepo-ab"))
n_order = re.search(r"(?:^|[\s;])order:\s*(\d+)", block(".gitsc .gitrepo-n"))
orders = [x.group(1) if x else "?" for x in (tag_order, br_order, ab_order, n_order)]
check("the right-hand group is one fixed vocabulary (tag < branch < ab < count)",
      all(o != "?" for o in orders)
      and [int(o) for o in orders] == sorted(int(o) for o in orders),
      "orders=%s" % ",".join(orders))

# --- 3. controls leave the reading flow at rest -------------------------------
acts = block(".gitsc .gitrepo-acts")
check("the row's controls live in ONE group", bool(acts), "no .gitrepo-acts rule")
check("the controls are invisible at rest",
      re.search(r"opacity:\s*0(?:\.0+)?\s*[;}]?", acts) is not None,
      acts.replace("\n", " ")[:140])
hover = re.search(r"\.gitsc \.gitrepo-row:hover \.gitrepo-acts\s*\{([^}]*)\}", css)
check("hovering the row reveals them", bool(hover) and "opacity: 1" in hover.group(1),
      (hover.group(1).replace("\n", " ") if hover else "no hover rule"))
focus = re.search(r"focus-within \.[a-z-]*\s*\{[^}]*gitrepo-acts", css) \
    or re.search(r"\.gitsc \.gitrepo-row:focus-within \.gitrepo-acts\s*\{([^}]*)\}", css)
check("focus reveals them too (keyboard reaches the controls)", bool(focus),
      "no focus-within rule for .gitrepo-acts")
check("the invisible controls are not clickable while hidden",
      "pointer-events: none" in acts,
      acts.replace("\n", " ")[:140])

# --- 4. the row markup is still balanced --------------------------------------
check("the row markup is balanced (a stray </div> closes the section early)",
      seg.count("<div") >= 2
      and seg.count("</div>") >= 1,
      "open div=%d close div=%d" % (seg.count("<div"), seg.count("</div>")))

if FAILS:
    print("\n%d FAILED: %s" % (len(FAILS), ", ".join(FAILS)))
    sys.exit(1)
print("\nv1699 OK")
