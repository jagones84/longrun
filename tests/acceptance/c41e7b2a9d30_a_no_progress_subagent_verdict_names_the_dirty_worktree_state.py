#!/usr/bin/env python3
"""c41e7b2a9d30 — a `no_progress` subagent verdict names the worktree state.

WHY (autodebug 20261229-1510): a coder child edited 7 files + wrote a green pin in
its worktree, then terminated `no_progress` with the work UNCOMMITTED. The parent
read FAILED and had to open the tree to discover the work was done and sitting
there. The verdict's failure text said nothing about it, so a less careful parent
could lose or re-delegate the work.

The fix: `_verdict(result, worktree=...)` appends the worktree's git state for a
`no_progress` cut — N uncommitted change(s), or 'CLEAN'. Fail-open: no worktree,
no git, a timeout -> the text is unchanged.

Run: python3 tests/acceptance/c41e7b2a9d30_a_no_progress_subagent_verdict_names_the_dirty_worktree_state.py
"""
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import subagent as S  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def _git_tree():
    d = tempfile.mkdtemp(prefix="sf-wt-1510-")
    subprocess.run(["git", "init", "-q", d], check=True)
    subprocess.run(["git", "-C", d, "config", "user.email", "a@b.c"], check=True)
    subprocess.run(["git", "-C", d, "config", "user.name", "t"], check=True)
    open(os.path.join(d, "base.txt"), "w").write("x\n")
    subprocess.run(["git", "-C", d, "add", "base.txt"], check=True)
    subprocess.run(["git", "-C", d, "commit", "-qm", "init"], check=True)
    return d


RES = {"status": "done", "termination": "no_progress", "last_state": {}}

# 1) a DIRTY worktree is named, with the count
wt = _git_tree()
open(os.path.join(wt, "new1.txt"), "w").write("a")
open(os.path.join(wt, "new2.txt"), "w").write("b")
ok, err = S._verdict(RES, wt)
check("a no_progress verdict over a dirty worktree names the uncommitted work",
      "UNCOMMITTED" in err and "2 UNCOMMITTED" in err and wt in err, err)
check("and the verdict is still a failure", ok is False, ok)

# 2) a CLEAN worktree says so (no false alarm)
wt2 = _git_tree()
ok2, err2 = S._verdict(RES, wt2)
check("a clean worktree is reported CLEAN, not accused of dirty files",
      "is CLEAN" in err2 and "UNCOMMITTED" not in err2, err2)

# 3) fail-open: no worktree, a bogus path, and a non-no_progress termination
ok3, err3 = S._verdict(RES)
check("no worktree given -> the old failure text is unchanged",
      "truncated: termination=no_progress" in err3 and "worktree" not in err3, err3)
ok4, err4 = S._verdict(RES, "/nonexistent/path/xyz")
check("a bogus worktree path never raises and adds nothing",
      ok4 is False and "worktree" not in err4, err4)
ok5, err5 = S._verdict({"status": "done", "termination": "completed"}, wt)
check("a COMPLETED run never gets a worktree accusation",
      ok5 is True and "UNCOMMITTED" not in err5, err5)

# 4) the field survives the persisted shrink slice
_s = S._shrink(dict(RES, worktree=wt))
check("the shrunk record keeps the worktree so a from-disk verdict can name it",
      _s.get("worktree") == wt, _s.get("worktree"))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
