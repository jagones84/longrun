#!/usr/bin/env python3
"""b4132c3038af — `git.sweep` prunes CLEAN+MERGED worktrees and keeps the rest.

WHY: the housekeeping rule (`clean+merged -> worktree remove + branch -d`) lived only as
prose and was skipped, so dead worktrees piled up (operator: "lascia tutti i WIP aperti").
This is the ONE tool ANY agent runs at task end. Safety is BY CONSTRUCTION: it must never
touch the main checkout, a DIRTY tree, a LIVE owner, a LOCKED tree or an UNMERGED branch.

Contract:
  A  dry_run PREVIEWS (removes nothing);
  B  a real sweep removes the clean+merged worktree AND its branch;
  C  it KEEPS: main, a dirty tree, an unmerged branch;
  D  the action is advertised by the registry and allowed by the PreToolUse guard.

Run: python3 tests/acceptance/b4132c3038af_git_sweep_prunes_clean_merged_worktrees_and_keeps_dirty_live_unmerged_and_main.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.core import repogit as RG  # noqa: E402
from longrun.tools import registry as REG  # noqa: E402

GUARD = os.path.join(REPO, "scripts", "hooks", "guard_git.py")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def git(root, *a):
    return subprocess.run(["git", "-C", root] + list(a), capture_output=True, text=True)


_TMP = tempfile.mkdtemp(prefix="sf-sweep-")
try:
    repo = os.path.join(_TMP, "r")
    os.makedirs(repo, exist_ok=True)
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "t@t")
    git(repo, "config", "user.name", "t")
    with open(os.path.join(repo, "f.txt"), "w") as f:
        f.write("base\n")
    git(repo, "add", "f.txt")
    git(repo, "commit", "-qm", "base")

    def add_wt(name):
        p = os.path.join(_TMP, name)
        git(repo, "worktree", "add", p, "-b", "evo/" + name)
        return p

    wt_merged = add_wt("merged")
    with open(os.path.join(wt_merged, "m.txt"), "w") as f:
        f.write("merged change\n")
    git(wt_merged, "add", "-A")
    git(wt_merged, "commit", "-qm", "merged work")
    git(repo, "merge", "--no-ff", "-m", "merge evo/merged", "evo/merged")   # now merged

    wt_empty = add_wt("empty")        # same commit as main -> merged, clean

    wt_dirty = add_wt("dirty")
    with open(os.path.join(wt_dirty, "f.txt"), "w") as f:
        f.write("uncommitted\n")      # dirty

    wt_unmerged = add_wt("unmerged")
    with open(os.path.join(wt_unmerged, "u.txt"), "w") as f:
        f.write("unique work\n")
    git(wt_unmerged, "add", "-A")
    git(wt_unmerged, "commit", "-qm", "unique, never merged")

    # A — dry run previews, removes nothing
    dry = RG.sweep_worktrees(repo, dry_run=True)
    dry_branches = [r["branch"] for r in dry["removed"]]
    check("A1 dry_run reports evo/merged as prunable", "evo/merged" in dry_branches, dry_branches)
    check("A2 dry_run removes NOTHING (the worktree still exists)", os.path.isdir(wt_merged))

    # B/C — real sweep
    res = RG.sweep_worktrees(repo, dry_run=False)
    removed = {r["branch"]: r for r in res["removed"]}
    kept = {k["branch"]: k["why"] for k in res["kept"]}
    check("B1 the clean+merged worktree is REMOVED", "evo/merged" in removed, removed.keys())
    check("B2 its directory is gone", not os.path.isdir(wt_merged))
    check("B3 its branch is deleted (merged)", not git(repo, "rev-parse", "--verify",
          "--quiet", "refs/heads/evo/merged").returncode == 0)
    check("B4 an EMPTY (=already-merged) worktree is also removed", "evo/empty" in removed,
          removed.keys())
    check("C1 the DIRTY tree is KEPT (never lose work)", "evo/dirty" in kept, kept)
    check("C2 the UNMERGED branch is KEPT", "evo/unmerged" in kept, kept)
    check("C3 the MAIN checkout is KEPT", any("main checkout" == w for w in kept.values()), kept)

    # D — advertised + allowed by the guard
    enum = REG.TOOL_SCHEMAS["git"]["properties"]["action"]["enum"] if hasattr(REG, "TOOL_SCHEMAS") else []
    check("D1 the registry advertises `sweep`", "sweep" in enum, enum)
    env = dict(os.environ, LONGRUN_TOOL="git", LONGRUN_ARGS=json.dumps({"action": "sweep"}))
    g = subprocess.run([sys.executable, GUARD], cwd=repo, env=env, capture_output=True, text=True)
    check("D2 the PreToolUse guard ALLOWS `git.sweep`", g.returncode == 0, g.stdout + g.stderr)
finally:
    shutil.rmtree(_TMP, ignore_errors=True)

ok = sum(RESULTS)
print("\n%d/%d PASS" % (ok, len(RESULTS)))
sys.exit(0 if ok == len(RESULTS) else 1)
