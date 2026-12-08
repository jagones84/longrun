#!/usr/bin/env python3
"""a13224f6fb4c — salvage recovers a dead session worktree WIP into a commit plus a review note

WHY: a NON-RUNNING session can leave a worktree DIRTY — uncommitted work that no ref
shows, invisible to every branch and lost by a prune. The operator's rule: the work must
be COMMITTED and a NOTE attached (the owner did not commit; it may have died) so ANOTHER
agent REVIEWS before merge. `git.salvage` is that ability; the retrieving agent — never
the dead one — writes the note.

Contract:
  A  a dirty linked worktree is recovered: committed on its OWN branch, tree clean after,
     untracked files included, and a note naming the review requirement;
  B  a CLEAN tree is refused (nothing to recover);
  C  the MAIN checkout is never a salvage target.

Run: python3 tests/acceptance/a13224f6fb4c_salvage_recovers_a_dead_session_worktree_wip_into_a_commit_plus_a_review_note.py
"""
import atexit
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.core import repogit as RG  # noqa: E402

_TMP = tempfile.mkdtemp(prefix="sf-salvage-")
atexit.register(lambda: shutil.rmtree(_TMP, ignore_errors=True))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def git(root, *argv):
    return subprocess.run(["git", "-C", root] + list(argv), capture_output=True, text=True)


def _mk_repo(path):
    os.makedirs(path, exist_ok=True)
    git(path, "init", "-q", "-b", "main")
    git(path, "config", "user.email", "t@t")
    git(path, "config", "user.name", "t")
    with open(os.path.join(path, "f.txt"), "w") as f:
        f.write("base\n")
    git(path, "add", "-A")
    git(path, "commit", "-qm", "base")
    return path


try:
    repo = _mk_repo(os.path.join(_TMP, "ws"))
    wt = os.path.join(_TMP, "wt")
    add = git(repo, "worktree", "add", wt, "-b", "evo/dead")
    check("setup: a linked worktree exists", add.returncode == 0, add.stderr)

    # The DEAD session left work: a modified tracked file + an UNTRACKED file.
    with open(os.path.join(wt, "f.txt"), "w") as f:
        f.write("work in progress\n")
    with open(os.path.join(wt, "new.txt"), "w") as f:
        f.write("untracked delta\n")

    res = RG.salvage_worktree(repo, wt, reason="dead session X left this unfinished")
    check("A1 salvage recovers the WIP (a commit is made)", res.get("ok") and res.get("recovered"), res)
    check("A2 the worktree is CLEAN after salvage",
          not git(wt, "status", "--porcelain").stdout.strip(),
          git(wt, "status", "--porcelain").stdout)
    sha = str(res.get("sha") or "")
    check("A3 the commit lands on the worktree's OWN branch",
          git(wt, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == "evo/dead"
          and bool(sha) and git(wt, "rev-parse", "HEAD").stdout.strip() == sha, sha)
    check("A4 untracked files are included by default",
          "new.txt" in git(wt, "show", "--name-only", "--format=", "HEAD").stdout,
          git(wt, "show", "--name-only", "--format=", "HEAD").stdout)
    note = git(repo, "notes", "--ref=longrun", "show", sha).stdout if sha else ""
    check("A5 the note carries the RETRIEVING agent's reason (the dead one cannot write it)",
          note.strip() == "dead session X left this unfinished", note)

    # A DEFAULT note (no reason given) states the review requirement in words.
    wt2 = os.path.join(_TMP, "wt2")
    git(repo, "worktree", "add", wt2, "-b", "evo/dead2")
    with open(os.path.join(wt2, "f.txt"), "w") as f2:
        f2.write("more wip\n")
    resd = RG.salvage_worktree(repo, wt2)
    sha_d = str(resd.get("sha") or "")
    note_d = git(repo, "notes", "--ref=longrun", "show", sha_d).stdout if sha_d else ""
    check("A6 a DEFAULT note states the review requirement (owner did not commit)",
          resd.get("recovered") is True and ("REVIEW" in note_d or "did not commit" in note_d),
          note_d)

    # A clean tree has nothing to recover — refused, not an empty commit.
    res2 = RG.salvage_worktree(repo, wt)
    check("B1 a CLEAN worktree is refused (nothing to recover)",
          res2.get("ok") is True and res2.get("recovered") is False and res2.get("clean") is True,
          res2)

    # The MAIN checkout is never salvaged (isolate first).
    res3 = RG.salvage_worktree(repo, repo, reason="should refuse")
    check("C1 the MAIN checkout is not a salvage target", res3.get("ok") is False, res3)
finally:
    pass

ok = sum(RESULTS)
print("\n%d/%d PASS" % (ok, len(RESULTS)))
sys.exit(0 if ok == len(RESULTS) else 1)
