#!/usr/bin/env python3
"""guard_paused_merge_abort_door — a paused integration merge has a sanctioned exit.

WHY: `evolve.merge` can leave MERGE_HEAD paused on the SHARED checkout when a
later gate (badge/arch sync, semantic check) refuses. The guard blocked every
`git merge` there — including `--abort` — so the only exit was a hand-run
bypass. The door opened here is narrow:

  * guard_git: `git merge --abort` on the shared checkout is ALLOWED only
    while a MERGE_HEAD actually exists in that checkout (no paused merge =
    still blocked; any other merge form stays blocked);
  * evolution.abort_op: aborts that paused integration merge only when its
    MERGE_HEAD is already an ancestor of `evo/<name>` (the experiment's work
    already landed / was superseded) — otherwise it REFUSES and leaves the
    paused merge untouched for a human to harmonise.
  * evolution._paused_merge_rows: a paused merge counts as resumable ONLY
    when every dirty row is staged-only (index status, clean worktree),
    zero unmerged, no untracked — unstaged/untracked work must refuse as
    DIRTY, never be swept into the merge commit;
  * evolution.abort_op: an UNKNOWN experiment (no `evo/<name>` branch)
    refuses BEFORE touching the shared checkout's paused merge;
  * guard_git: the bare `git merge --abort` door additionally requires the
    shared checkout to be on the CONFIGURED merge branch
    (`evo.merge_branch` / `LONGRUN_EVO_MERGE`). The hook cannot apply
    abort_op's ancestor check (a shell abort names no experiment) — the
    ancestor-checked path is the `evolve` tool.

Run: python3 tests/acceptance/37c6099829b3_guard_paused_merge_abort_door.py
"""
import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_TMP = tempfile.mkdtemp(prefix="paused-merge-door-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(_TMP, "data")
os.environ["LONGRUN_DATA_HOME"] = os.path.join(_TMP, "home")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_TMP, "cfg")
# The fixture's integration branch is `main`; the guard's tightened door
# resolves the configured merge branch from LONGRUN_EVO_MERGE first
# (mirroring evolution._cfg_self), so pin it here.
os.environ["LONGRUN_EVO_MERGE"] = "main"
for _d in ("data", "home", "cfg"):
    os.makedirs(os.path.join(_TMP, _d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "scripts", "hooks"))
sys.path.insert(0, os.path.join(REPO, "src"))
import guard_git  # noqa: E402
from longrun.core import evolution as ev  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:400]) if detail and not ok else ""))


def _git(root, *argv):
    return subprocess.run(["git", "-C", root] + list(argv),
                          capture_output=True, text=True)


def _write(root, name, text):
    with open(os.path.join(root, name), "w") as f:
        f.write(text)


def decide(target, sub, seg):
    with contextlib.redirect_stdout(io.StringIO()):
        return guard_git._decide_op(target, sub, seg, target, {target})


def _merge_head(root):
    return _git(root, "rev-parse", "--verify", "--quiet", "MERGE_HEAD").stdout.strip()


BLOCK, ALLOW = 2, 0
shared = os.path.join(_TMP, "shared")
os.makedirs(shared)

try:
    _git(shared, "init", "-q", "-b", "main")
    _git(shared, "config", "user.email", "t@t")
    _git(shared, "config", "user.name", "t")
    _write(shared, "f.txt", "base\n")
    _git(shared, "add", "-A")
    _git(shared, "commit", "-qm", "base")

    # evo/superseded: the experiment whose work later lands on main by another
    # route, leaving a paused integration merge of it behind.
    _git(shared, "branch", "evo/superseded")
    _git(shared, "checkout", "-q", "evo/superseded")
    _write(shared, "f.txt", "experiment\n")
    _git(shared, "commit", "-qam", "experiment change")
    exp_tip = _git(shared, "rev-parse", "HEAD").stdout.strip()
    _git(shared, "checkout", "-q", "main")
    _write(shared, "f.txt", "main change\n")
    _git(shared, "commit", "-qam", "main change")
    _git(shared, "merge", "evo/superseded", "-m", "land experiment")
    # (that merge conflicts and pauses — exactly the state under test; if git
    # somehow auto-resolved, force the paused state below instead)
    if not _merge_head(shared):
        _git(shared, "merge", "--abort")
        _git(shared, "reset", "--hard", "HEAD~1")
        _write(shared, "f.txt", "main change\n")
        _git(shared, "commit", "-qam", "main change")
        _git(shared, "merge", "--no-commit", "evo/superseded")
    check("setup: a merge is paused on the shared checkout",
          _merge_head(shared) == exp_tip, (_merge_head(shared), exp_tip))

    # ---- guard: --abort allowed ONLY while MERGE_HEAD exists ----
    check("guard allows `git merge --abort` while MERGE_HEAD exists",
          decide(shared, "merge", "git merge --abort") == ALLOW)
    check("guard still blocks a real `git merge <branch>` on the shared checkout",
          decide(shared, "merge", "git merge evo/superseded") == BLOCK)
    check("guard still blocks `git merge --abort <branch>` (not the bare abort form)",
          decide(shared, "merge", "git merge --abort evo/superseded") == BLOCK)

    # ---- evolution: MERGE_HEAD is ancestor of evo/superseded -> abort ----
    r = ev.abort_op("superseded", self_flag=False, repo=shared)
    check("evolve abort_op aborts the paused integration merge (ancestor case)",
          r.get("ok") is True and r.get("aborted") == "merge", r)
    check("... and MERGE_HEAD is gone, tree restored to the pre-merge state",
          not _merge_head(shared)
          and open(os.path.join(shared, "f.txt")).read() == "main change\n",
          (_merge_head(shared), open(os.path.join(shared, "f.txt")).read()))
    check("guard blocks `git merge --abort` again once no merge is paused",
          decide(shared, "merge", "git merge --abort") == BLOCK)

    # ---- evolution refuses when MERGE_HEAD is NOT an ancestor ----
    _git(shared, "checkout", "-q", "-b", "evo/other", "HEAD~1")
    _write(shared, "f.txt", "other experiment\n")
    _git(shared, "commit", "-qam", "other change")
    other_tip = _git(shared, "rev-parse", "HEAD").stdout.strip()
    _git(shared, "checkout", "-q", "main")
    _git(shared, "merge", "--no-commit", "evo/other")
    check("setup: a foreign merge is paused on the shared checkout",
          _merge_head(shared) == other_tip, (_merge_head(shared), other_tip))
    r2 = ev.abort_op("superseded", self_flag=False, repo=shared)
    check("evolve abort_op REFUSES a paused merge whose MERGE_HEAD is not an "
          "ancestor of evo/<name>",
          r2.get("ok") is False and _merge_head(shared) == other_tip, r2)

    # ---- (b) abort_op: unknown experiment refuses BEFORE touching the merge ----
    r_unknown = ev.abort_op("nonexistent", self_flag=False, repo=shared)
    check("(b) abort_op REFUSES an unknown experiment (no evo/<name> branch) "
          "and leaves the paused merge untouched",
          r_unknown.get("ok") is False and _merge_head(shared) == other_tip
          and "unknown" in str(r_unknown.get("error", "")).lower(), r_unknown)

    # ---- (a) _paused_merge_rows: only staged-only rows are resumable ----
    check("(a) _paused_merge_rows accepts staged-only rows",
          ev._paused_merge_rows(["M  f.txt", "A  new.txt"]) is True)
    check("(a) _paused_merge_rows REFUSES unstaged work (would sweep into merge commit)",
          ev._paused_merge_rows([" M f.txt"]) is False
          and ev._paused_merge_rows(["M  f.txt", " M g.txt"]) is False
          and ev._paused_merge_rows(["MM f.txt"]) is False)
    check("(a) _paused_merge_rows REFUSES untracked and unmerged rows",
          ev._paused_merge_rows(["?? stray.txt"]) is False
          and ev._paused_merge_rows(["UU f.txt"]) is False)
    check("(a) _paused_merge_rows REFUSES an empty dirty set",
          ev._paused_merge_rows([]) is False
          and ev._paused_merge_rows(["", "   "]) is False)

    # ---- (c) guard: --abort door requires the CONFIGURED merge branch ----
    check("(c) guard allows --abort on the configured merge branch (main)",
          decide(shared, "merge", "git merge --abort") == ALLOW)
    os.environ["LONGRUN_EVO_MERGE"] = "Experimental-Refactor"
    check("(c) guard BLOCKS --abort when the checkout is not on the configured "
          "merge branch (config flipped, MERGE_HEAD still present)",
          decide(shared, "merge", "git merge --abort") == BLOCK
          and _merge_head(shared) == other_tip)
    os.environ["LONGRUN_EVO_MERGE"] = "main"
    _git(shared, "merge", "--abort")
    _git(shared, "checkout", "-q", "-b", "feature", "main")
    _git(shared, "merge", "--no-commit", "evo/other")
    check("(c) setup: merge paused on non-merge branch `feature`",
          _merge_head(shared) == other_tip)
    check("(c) guard BLOCKS --abort for a paused merge on a non-merge branch",
          decide(shared, "merge", "git merge --abort") == BLOCK)
    _git(shared, "merge", "--abort")  # test cleanup, direct git
    _git(shared, "checkout", "-q", "main")

    # ---- (d) guard door stays shut with no paused merge, on-branch or not ----
    check("(d) guard BLOCKS --abort with no MERGE_HEAD (nothing paused)",
          decide(shared, "merge", "git merge --abort") == BLOCK)
finally:
    shutil.rmtree(_TMP, ignore_errors=True)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
