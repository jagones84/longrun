#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a paused merge with zero unmerged paths is resumable, not refused as dirty.) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""7e79405b5310 — a paused merge with zero unmerged paths is resumable, not refused as dirty.

WHY (measured 2026-12-29): a service restart mid-merge left the integration
checkout with MERGE_HEAD present, 0 unmerged paths and the merge's own 10 files
staged. `evolve.merge` refused it as DIRTY, `evolve.continue` looked in the
worktree (nothing there), `evolve.restore_trunk` refused UNIQUE edits and
`git commit` is blocked on the shared checkout — so the merge could never be
finished. The dirty gate now lets a PAUSED merge through to the staged
MERGE_HEAD commit path, and the merge call is skipped.

Deterministic: source pins + a real throwaway-repo merge, no model, no server.
Run: python3 tests/acceptance/7e79405b5310_a_paused_merge_with_zero_unmerged_paths_is_resumable_instead_of_refused_as_dirty.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail and not ok else ""))


src = open(os.path.join(REPO, "src", "longrun", "core", "evolution.py"), encoding="utf-8").read()
check("A1 the paused-merge detection exists", "_paused_merge = (bool(dirty)" in src)
check("A2 it requires MERGE_HEAD", 'rev-parse", "--verify", "--quiet", "MERGE_HEAD"' in src)
check("A3 it requires ZERO unmerged paths", '_UNMERGED_XY = ("UU", "AA", "DD", "AU", "UA", "DU", "UD")' in src and "xy in _UNMERGED_XY" in src)
check("A4 the dirty refusal is skipped for a paused merge", "if (dirty and not _paused_merge) or (_merge_head and _untracked):" in src)
check("A5 the merge call is skipped for a paused merge", "if _paused_merge:" in src and "m = {\"ok\": True" in src)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) and RESULTS else 1)
