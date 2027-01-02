#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the harness WIP notice gives a phantom-dir the ONLY remedy that works) — pins wording/structure/call-shape in agent; drift reddens it with the behaviour intact
"""a09731adb484 — the harness WIP notice gives a phantom-dir the ONLY remedy that works

WHY (measured live 2026-12-13): the phantom folder `evo-jobthread-worker-link` sat in the
agent worktree root (`.git` pointed at a vanished gitdir, so `git status` failed and
`git worktree list` never named it). `repogit._phantom_dirs` correctly warned, and the
harness relayed it — but it built ONE generic sentence naming `git.salvage` and
`git.worktree_remove` as the remedy, while the `phantom-dir` summary it embedded in the
SAME message says those tools CANNOT take it ("sweep cannot take it: it is not a linked
worktree"). The model was thus told, in one breath, to run a tool that must fail. The two
halves of one injection disagreed.

Contract (`repogit.wip_warning_notice`, the ONE relayed-text builder beside `wip_warnings`):
  A  a real WIP warning (orphan-wip/unowned-wip/scratch-tree) keeps its tool remedy —
     the notice names `git.salvage`/`git.worktree_remove` AND its summary is embedded;
  B  a phantom-dir gets a HYGIENE sentence: it says those tools CANNOT take it and points
     at the only act that works (remove/move BY HAND) — the tools are named as UNAVAILABLE,
     never as the remedy;
  C  a MIXED turn carries BOTH sentences, each scoped to its KIND (the WIP remedy never
     wraps a phantom summary and vice-versa);
  D  the builder is pure (empty/None in → "" out) and the harness CALLS it (the inline
     generic header that contradicted the summary is gone).

Run: python3 tests/acceptance/a09731adb484_the_harness_wip_notice_gives_a_phantom_dir_the_only_remedy_that_works_never_git_salvage_worktree_remove.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.core import repogit as RG  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


PH = {"kind": "phantom-dir", "path": "/root/evo-jobthread-worker-link", "branch": "",
      "dirty": 0, "owner": "",
      "summary": "evo-jobthread-worker-link: a folder in the worktree root git does not "
                 "list — a dead worktree's leftover or a misplaced folder: inspect it, "
                 "then remove or move it by hand (sweep cannot take it: it is not a "
                 "linked worktree)"}
WIP = {"kind": "orphan-wip", "path": "/root/evo/dead", "branch": "evo/dead", "dirty": 2,
       "owner": "s1",
       "summary": "evo/dead: 2 uncommitted file(s) and NO live owner — salvage or review "
                  "before anyone prunes it"}

# --- A. a real WIP keeps its tool remedy, and its summary is embedded ---------------
a = RG.wip_warning_notice([WIP])
check("A1 a real WIP notice says 'Uncommitted work needs a decision'",
      "Uncommitted work needs a decision" in a, a)
check("A2 a real WIP notice names the tool remedies (salvage / worktree_remove)",
      "git.salvage" in a and "git.worktree_remove" in a, a)
check("A3 a real WIP notice embeds the warning's OWN summary",
      "evo/dead" in a and "NO live owner" in a, a)
check("A4 a real WIP notice carries NO phantom/hygiene sentence",
      "hygiene" not in a, a)

# --- B. a phantom-dir gets the ONLY remedy that works --------------------------------
b = RG.wip_warning_notice([PH])
check("B1 a phantom notice is a HYGIENE sentence, not 'Uncommitted work needs a decision'",
      "hygiene" in b.lower() and "Uncommitted work needs a decision" not in b, b)
check("B2 a phantom notice states the git tools CANNOT take it",
      "CANNOT take it" in b, b)
check("B3 a phantom notice points at the act that works (remove/move BY HAND)",
      "BY HAND" in b and "shell.exec" in b, b)
check("B4 a phantom notice embeds the phantom's OWN summary (names the folder)",
      "evo-jobthread-worker-link" in b, b)
# the DEFECT: the generic header used to instruct `salvage it (git.salvage)`. That exact
# instruction must NOT appear for a phantom — the tools may only be named as unavailable.
check("B5 a phantom notice never INSTRUCTS 'salvage it (`git.salvage`)'",
      "salvage it (`git.salvage`)" not in b, b)

# --- C. a MIXED turn carries BOTH, each scoped to its kind ---------------------------
c = RG.wip_warning_notice([WIP, PH])
check("C1 a mixed notice carries the WIP sentence AND the hygiene sentence",
      "Uncommitted work needs a decision" in c and "hygiene" in c.lower(), c)
check("C2 in the mixed notice the WIP summary and the phantom summary are both present",
      "evo/dead" in c and "evo-jobthread-worker-link" in c, c)
# the WIP remedy sentence must be built ONLY from the non-phantom warnings: the phantom
# summary must NOT be glued onto "...prune a dirty branch tree."
_c1 = c.find("Uncommitted work needs a decision")
_c2 = c.find("Worktree-root hygiene")
check("C3 the WIP sentence precedes the hygiene sentence and neither wraps the other",
      0 <= _c1 < _c2, (_c1, _c2))
_wip_clause = c[_c1:_c2] if _c2 > _c1 else ""
check("C4 the WIP clause does NOT embed the phantom's summary",
      "evo-jobthread-worker-link" not in _wip_clause, _wip_clause)

# --- D. pure, and the harness CALLS it ----------------------------------------------
check("D1 the builder is pure: no/None/empty warnings give an empty string",
      RG.wip_warning_notice(None) == "" and RG.wip_warning_notice([]) == "", "non-empty")
agent = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
             encoding="utf-8").read()
check("D2 the harness builds the notice via `repogit.wip_warning_notice`",
      "wip_warning_notice(_ww)" in agent, "")
check("D3 the harness still injects it as `wip-warning` and dedupes/resets the state",
      '"wip-warning"' in agent and 'sess.pop("git_wip_seen", None)' in agent, "")
# the DEFECT's signature: the old inline generic header (that offered the tools for a
# phantom) is gone from agent.py — the text now has ONE home.
check("D4 the old inline generic header is gone from agent.py",
      "A BRANCH tree holds " not in agent, "")

ok = sum(RESULTS)
print("\n%d/%d PASS" % (ok, len(RESULTS)))
sys.exit(0 if ok == len(RESULTS) else 1)
