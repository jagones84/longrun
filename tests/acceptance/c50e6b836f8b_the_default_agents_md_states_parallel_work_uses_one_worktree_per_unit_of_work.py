#!/usr/bin/env python3
"""c50e6b836f8b — the default AGENTS.md states parallel work, one worktree each.

WHY: the harness default mentioned `worktree` exactly ONCE (AGENTS.md:57), and that
line is the ROLLBACK PROHIBITION ("never ... over a dirty worktree") — the opposite
of a parallelism rule. The working rule the operator actually relies on (split
independent work into parallel agents, one linked worktree each, merge afterwards)
lived only in the `gitevolve` skill and in the Architect's OWN ROLE.md seed, both
NARROWER than the default, so a plain agent in any project never learned it.

This pins the SECTION, not its wording: the heading exists, it sits between
`## Non-negotiables` and `## Source layout`, it carries the three ideas that make
it actionable (worktree, parallel, `git merge --no-ff`), and it names NO concrete
branch — `Experimental-Refactor` is one repository's branch and has no place in a
global default.

Run: python3 tests/acceptance/c50e6b836f8b_...py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
AGENTS = os.path.join(REPO, "AGENTS.md")
RESULTS = []

HEADING = "## Parallel work — one worktree per unit of work"


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


src = open(AGENTS, encoding="utf-8").read()
lines = src.splitlines()

check("A1 AGENTS.md exists and is readable", bool(src.strip()))
check("A2 the section heading exists verbatim", HEADING in src)

# ---- B: the section's BODY, between its heading and the next `## ` heading ----
start = src.find(HEADING)
body = ""
end = -1
if start >= 0:
    after = src[start + len(HEADING):]
    nxt = after.find("\n## ")
    end = start + len(HEADING) + (nxt if nxt >= 0 else len(after))
    body = src[start:end]

check("B1 the section has a non-empty body", len(body) > len(HEADING) + 100,
      "%d chars" % len(body))

check("B2 the body names a worktree", "worktree" in body)
check("B3 the body says the parts run IN PARALLEL",
      "IN PARALLEL" in body or "in parallel" in body.lower())
check("B4 the body names the ONE way to land a branch (`evolve{action:'merge'}`)",
      "evolve{action:'merge'" in body)
check("B4b the body says a hand-run merge on the shared checkout is refused BY DESIGN",
      "REFUSED" in body and "guard_git.py" in body)
check("B5 the body points at the `gitevolve` skill for the mechanics",
      "gitevolve" in body)

# ---- C: no repository-specific branch leaks into the GLOBAL default ----
check("C1 the section does not hardcode a repository branch name",
      "Experimental-Refactor" not in body)
check("C2 the whole file carries no other repository's branch either",
      "Experimental-Refactor" not in src)

# ---- D: POSITION — after `## Non-negotiables`, before `## Source layout` ----
non_neg = next((i for i, ln in enumerate(lines) if ln.startswith("## Non-negotiables")), -1)
par = next((i for i, ln in enumerate(lines) if ln.startswith(HEADING)), -1)
source = next((i for i, ln in enumerate(lines)
               if ln.startswith("## Source layout")), -1)
check("D1 all three anchors are present",
      non_neg >= 0 and par >= 0 and source >= 0, (non_neg, par, source))
check("D2 the section sits AFTER `## Non-negotiables`", par > non_neg, (non_neg, par))
check("D3 the section sits BEFORE `## Source layout`",
      par < source, (par, source))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
