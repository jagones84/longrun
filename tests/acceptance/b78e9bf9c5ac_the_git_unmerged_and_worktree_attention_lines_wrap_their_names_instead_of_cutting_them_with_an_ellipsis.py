#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the git unmerged and worktree-attention lines WRAP their names instead of cutting them with an e) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""b78e9bf9c5ac — the git unmerged and worktree-attention lines WRAP their names instead of cutting them with an ellipsis

WHY: the operator (2026-12-13): *"in image 2 i cant see all the text its not wrapped …
it a webui graphical problem fix please"*. The Source panel's `N unmerged branches …` line
and its `N worktrees need attention` alert both end in a `<span class="git-unmerged-names">`
whose CSS was `overflow: hidden; text-overflow: ellipsis; white-space: nowrap` — so a long
branch list or worktree summary was CUT with an ellipsis. A row whose whole point is to NAME
the unmerged branches / the unowned worktree must SHOW the names; the fix makes both lines
wrap (`flex-wrap: wrap` + a full-width names line + `overflow-wrap: anywhere`).

Contract (static, like the sibling pin `0bc27291499c` D3):
  A  the names span no longer truncates — no `text-overflow: ellipsis` and no
     `white-space: nowrap` on `.git-unmerged-names`;
  B  it WRAPS a long token — `overflow-wrap: anywhere` (or `word-break`);
  C  BOTH rows WRAP their children: `.git-unmerged` and `.git-wipwarn` carry `flex-wrap: wrap`;
  D  the two rows still ship (`git-unmerged` / `git-wipwarn` in 20-git.js), so the fix targets
     the live markup, not a dead selector.

Run: python3 tests/acceptance/b78e9bf9c5ac_the_git_unmerged_and_worktree_attention_lines_wrap_their_names_instead_of_cutting_them_with_an_ellipsis.py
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


CSS = open(os.path.join(REPO, "webui", "assets", "app.css"), encoding="utf-8").read()
JS = open(os.path.join(REPO, "webui", "assets", "app", "20-git.js"), encoding="utf-8").read()


def rule(sel):
    """The declaration block of a selector, whitespace-normalised. `\\s*\\{` after the
    selector keeps `.git-unmerged` from matching the longer `.git-unmerged-names`."""
    hits = re.findall(re.escape(sel) + r"\s*\{([^}]*)\}", CSS)
    return " ".join(hits[-1].split()) if hits else ""


_names = rule(".gitsc .git-unmerged-names")
_un = rule(".gitsc .git-unmerged")
_wip = rule(".gitsc .git-wipwarn")

check("A1 the names span is no longer cut — no `text-overflow: ellipsis`",
      _names and "text-overflow: ellipsis" not in _names, _names)
check("A2 the names span no longer forces `white-space: nowrap`",
      _names and "white-space: nowrap" not in _names, _names)
check("B1 the names WRAP a long token (`overflow-wrap: anywhere` / `word-break`)",
      "overflow-wrap: anywhere" in _names or "word-break" in _names, _names)
check("C1 the unmerged row WRAPS its children (`flex-wrap: wrap`)",
      "flex-wrap: wrap" in _un, _un)
check("C2 the worktree-attention row WRAPS its children (`flex-wrap: wrap`)",
      "flex-wrap: wrap" in _wip, _wip)
check("D1 both rows still use the shipped `git-unmerged-names` span",
      "git-unmerged-names" in JS and "git-unmerged" in JS and "git-wipwarn" in JS, "")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
