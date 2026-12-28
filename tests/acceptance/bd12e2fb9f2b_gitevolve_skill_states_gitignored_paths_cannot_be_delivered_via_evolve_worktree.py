#!/usr/bin/env python3
"""bd12e2fb9f2b — gitevolve skill states gitignored paths cannot be delivered via evolve worktree.

WHY (autodebug 20261227-1200-bf2683773317-rules-dedup-evolve-impossible): an
architect brief scoped the gitignored `.longrun/rules/*.md` and demanded
"implement via evolve worktree ONLY" — impossible, because a worktree never
contains gitignored files and `evolve.commit` refuses them. The gitevolve
skill (the ONE git/evolve workflow every brief points at) never said so.
This pin locks: (1) the skill states gitignored paths cannot be delivered
via an evolve worktree; (2) it names `.longrun/rules/` as the example;
(3) it names the sanctioned doors (`rules.save` /
`improve.propose(scope=project)`) a brief must scope instead.

Deterministic: reads the skill file only. No server, model or network.
Run: python3 tests/acceptance/bd12e2fb9f2b_gitevolve_skill_states_gitignored_paths_cannot_be_delivered_via_evolve_worktree.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail and not ok else ""))


with open(os.path.join(REPO, "skills/core/gitevolve/SKILL.md"), encoding="utf-8") as _f:
    _skill = _f.read()
_bullet = next((ln for ln in _skill.splitlines()
                if "gitignored paths cannot be delivered via an evolve worktree" in ln.lower()), "")

check("A1 gitevolve: gitignored paths cannot be delivered via an evolve worktree",
      bool(_bullet))
check("A2 gitevolve: names .longrun/rules/ as a gitignored example",
      ".longrun/rules/" in _bullet)
check("A3 gitevolve: names the sanctioned door rules.save",
      "rules.save" in _bullet)
check("A4 gitevolve: names the sanctioned door improve.propose(scope=project)",
      "improve.propose(scope=project)" in _bullet)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
