#!/usr/bin/env python3
"""37dd195addc2 — sweep prunes CLEAN+MERGED trees even with a live owner; phantom dirs are reported, never deleted.

WHY: `alive` names the owner SESSION (a turn in flight ANYWHERE — including the very
session running the sweep), not work in THAT tree, so a clean+merged tree with
`alive:true` rotted forever and had to be removed by hand. And a dead folder in the
worktree root (not a valid repo, so `git worktree list` never names it) was invisible
to every tool.

Contract:
  A  a CLEAN+MERGED worktree whose owner session is LIVE is still pruned (nothing to
     lose: the tip is on target, `branch -d` refuses otherwise), and the removal
     records `was_alive`;
  B  a DETACHED tree with a live owner is KEPT (`why: alive` — no branch to judge merged);
  C  an UNMERGED branch with a live owner is KEPT (`why: unmerged`);
  D  a plain folder in the worktree root git never listed appears in `phantom_dirs`
     AND as a `phantom-dir` warning, and sweep (even real) never deletes it;
  E  the registry documents both behaviours.

Run: python3 tests/acceptance/37dd195addc2_sweep_prunes_clean_merged_trees_even_with_a_live_session_owner_and_reports_phantom_dirs.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

_TMP = tempfile.mkdtemp(prefix="sf-sweep-alive-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(_TMP, "data")
os.environ["LONGRUN_GIT_WORKTREES_ROOT"] = os.path.join(_TMP, "wt-root")

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.core import repogit as RG  # noqa: E402
from longrun.tools import registry as REG  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def git(root, *a):
    return subprocess.run(["git", "-C", root] + list(a), capture_output=True, text=True)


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

    wtroot = os.environ["LONGRUN_GIT_WORKTREES_ROOT"]
    os.makedirs(wtroot, exist_ok=True)

    # A — clean+merged, owner session LIVE (the session running the sweep itself)
    wt_done = os.path.join(wtroot, "done")
    git(repo, "worktree", "add", wt_done, "-b", "evo/sweep-done")
    with open(os.path.join(wt_done, "d.txt"), "w") as f:
        f.write("done work\n")
    git(wt_done, "add", "-A")
    git(wt_done, "commit", "-qm", "done work")
    git(repo, "merge", "--no-ff", "-m", "merge evo/sweep-done", "evo/sweep-done")
    RG.owner_register(wt_done, "sess-alive-1")
    live = {"sess-alive-1", "sess-alive-2", "sess-alive-3"}

    rep = RG.worktrees_report(repo, alive_sids=live)
    row = next((r for r in rep["worktrees"]
                if r.get("branch") == "evo/sweep-done"), None)
    check("A1 the merged row reads alive (its session has a turn in flight)",
          row is not None and row.get("alive") is True,
          (row or {}).get("alive"))

    # NOTE: sweep_worktrees reads liveness from the runtime, so drive the calls with a
    # monkeypatched active set: the owners above all have a turn in flight.
    import longrun.core.events as _ev
    _real_active = _ev.active_sessions
    _ev.active_sessions = lambda: set(live)
    try:
        dry = RG.sweep_worktrees(repo, dry_run=True)
        dry_rm = {r["branch"]: r for r in dry["removed"]}
        check("A2 dry_run still prunes the clean+merged LIVE tree",
              "evo/sweep-done" in dry_rm, dry_rm.keys())
        check("A3 the preview marks was_alive for transparency",
              bool(dry_rm.get("evo/sweep-done", {}).get("was_alive")), dry_rm)

        # B — detached + live owner is KEPT
        wt_det = os.path.join(wtroot, "detached")
        git(repo, "worktree", "add", "--detach", wt_det)
        RG.owner_register(wt_det, "sess-alive-2")
        dry2 = RG.sweep_worktrees(repo, dry_run=True)
        kept2 = {k["branch"]: k["why"] for k in dry2["kept"]}
        check("B1 a DETACHED tree with a live owner is KEPT",
              "(detached)" in kept2 and kept2["(detached)"] == "alive", kept2)

        # C — unmerged + live owner is KEPT as unmerged
        wt_todo = os.path.join(wtroot, "todo")
        git(repo, "worktree", "add", wt_todo, "-b", "evo/sweep-todo")
        with open(os.path.join(wt_todo, "u.txt"), "w") as f:
            f.write("unique\n")
        git(wt_todo, "add", "-A")
        git(wt_todo, "commit", "-qm", "unique, never merged")
        RG.owner_register(wt_todo, "sess-alive-3")
        dry3 = RG.sweep_worktrees(repo, dry_run=True)
        kept3 = {k["branch"]: k["why"] for k in dry3["kept"]}
        check("C1 an UNMERGED branch with a live owner is KEPT",
              kept3.get("evo/sweep-todo") == "unmerged", kept3)

        # D — phantom dir: visible, never deleted
        phantom = os.path.join(wtroot, "dead-leftover")
        os.makedirs(phantom, exist_ok=True)
        with open(os.path.join(phantom, "note.txt"), "w") as f:
            f.write("not a worktree\n")
        rep2 = RG.worktrees_report(repo, alive_sids=live)
        check("D1 phantom_dirs names the dead folder",
              any(str(p).endswith("dead-leftover") for p in rep2.get("phantom_dirs", [])),
              rep2.get("phantom_dirs"))
        check("D2 a phantom-dir warning speaks (same list the panel shows)",
              any(w.get("kind") == "phantom-dir" and
                  str(w.get("path", "")).endswith("dead-leftover")
                  for w in rep2.get("warnings", [])),
              [w.get("kind") for w in rep2.get("warnings", [])])
        dry4 = RG.sweep_worktrees(repo, dry_run=True)
        touched = [r for r in dry4["removed"]
                   if str(r.get("path", "")).endswith("dead-leftover")]
        check("D3 dry_run never lists the phantom as removed", not touched, dry4["removed"])
        real = RG.sweep_worktrees(repo, dry_run=False)
        check("D4 a REAL sweep never deletes the phantom folder",
              os.path.isdir(phantom), real["removed"])
        rm_real = {r["branch"]: r for r in real["removed"]}
        check("D5 the real sweep DID prune the clean+merged live tree",
              "evo/sweep-done" in rm_real, rm_real.keys())
        check("D6 its directory is gone", not os.path.exists(wt_done))
        check("D7 its branch is deleted",
              git(repo, "rev-parse", "--verify", "--quiet",
                  "refs/heads/evo/sweep-done").returncode != 0)
    finally:
        _ev.active_sessions = _real_active

    # E — documented where agents read it
    _guide = getattr(REG, "_SUBTOOL_GUIDANCE", {}) or {}
    sweep_desc = str(_guide.get("git.sweep", "") or "")
    wt_desc = str(_guide.get("git.worktrees", "") or "")
    check("E1 git.sweep documents the live-owner rule",
          "was_alive" in sweep_desc, sweep_desc[:200])
    check("E2 git.worktrees documents phantom-dir",
          "phantom-dir" in wt_desc, wt_desc[:200])
finally:
    shutil.rmtree(_TMP, ignore_errors=True)

ok = sum(RESULTS)
print("\n%d/%d PASS" % (ok, len(RESULTS)))
sys.exit(0 if ok == len(RESULTS) else 1)
