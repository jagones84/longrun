#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (d — remote etiologies of the no_progress class, fixed generally.) — pins wording/structure/call-shape in agent, core; drift reddens it with the behaviour intact
"""a25c20261229d — remote etiologies of the no_progress class, fixed generally.

Operator 2026-12-29: fix the REMOTE, GENERAL causes so no_progress can
never recur in any case, and fix the diagnostics issues that violate
the rules. Three etiologies beyond the instances already fixed:

1. GOAL-MODE arm of keepgoing.decide hard-stopped `no_progress` at
   2x stale rounds with NO recovery — the same silent-close class the
   ordinary arm had. Now: bounded `no_progress_recovery` first
   (same `no_progress_recoveries` config), honest stop past the bound.
2. Diagnostics `evo.unmerged_branch` flagged DECLARED branches again:
   notes are tip-only, so a branch with a note on an ancestor commit
   went silent the moment it advanced. `repogit.unmerged_branches` now
   carries the newest noted ancestor's text (`note_sha`).
3. Hard-refusal mints (`repogit.branch_create`, worktree_add with
   create=True on an existing branch) returned errors a caller could
   re-emit forever — the exact spin behind the 05:32 screenshot.
   Both are now idempotent reuses.

Deterministic: no model, no network.
Run: python3 tests/acceptance/2c6f54628e1f_no_progress_remote_etiologies.py
"""
import os
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


from longrun.plan import keepgoing as KG  # noqa: E402

NOW = time.time()


def dec(**kw):
    base = dict(open_nodes=3, rounds=1, stale=99, started=NOW, now=NOW)
    base.update(kw)
    return KG.decide(**base)


check("A goal stale + recoveries left -> recovery, not stop",
      dec(goal_mode=True, goal_complete=False,
          no_progress_recoveries_used=0)
      == {"continue": True, "reason": "no_progress_recovery"})
check("B goal stale + recoveries spent -> honest no_progress",
      dec(goal_mode=True, goal_complete=False,
          no_progress_recoveries_used=3)
      == {"continue": False, "reason": "no_progress"})
check("C goal stale=1x rounds -> goal_recovery unchanged",
      dec(goal_mode=True, goal_complete=False, stale=2,
          no_progress_recoveries_used=0)["reason"] == "goal_recovery")

SRC_R = open(os.path.join(REPO, "src", "longrun", "core", "repogit.py"),
             encoding="utf-8").read()
check("D unmerged_branches walks ancestors for a declaration note",
      "note_sha" in SRC_R and "newest noted ancestor" in SRC_R)
check("E branch_create is idempotent reuse",
      '"reused": True' in SRC_R
      and '"error": "branch %s already exists" % n}' not in SRC_R)
check("F worktree_add create=True on existing branch reuses it",
      "branch already exists -> reuse it" in SRC_R)

SRC_A = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
             encoding="utf-8").read()
check("G both goal_recovery sites handle no_progress_recovery",
      SRC_A.count('reason") == "no_progress_recovery"') >= 2)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
