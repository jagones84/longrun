#!/usr/bin/env python3
"""paused_merge_resume_real_repo — a paused integration merge resumes safely.

WHY: `evolve.merge` gained a paused-merge resume path (MERGE_HEAD present,
result already staged). The existing pin
(`guard_paused_merge_abort_door.py`) checks `_paused_merge_rows` on canned
porcelain strings only. This pin drives the REAL code against a REAL
throwaway git repo:

  (a) staged-only paused merge  -> merge() commits it, MERGE_HEAD gone,
      both sides' files present in HEAD;
  (b) unstaged edit on top of the paused merge -> merge() REFUSES as DIRTY
      naming the file, paused merge untouched (nothing swept in);
  (c) untracked file on top of the paused merge -> merge() REFUSES and
      leaves the paused merge untouched.

Run: python3 tests/acceptance/76c6a5d3892e_paused_merge_resume_real_repo.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_TMP = tempfile.mkdtemp(prefix="paused-merge-resume-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(_TMP, "data")
os.environ["LONGRUN_DATA_HOME"] = os.path.join(_TMP, "home")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_TMP, "cfg")
for _d in ("data", "home", "cfg"):
    os.makedirs(os.path.join(_TMP, _d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.core import evolution as ev  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:500]) if detail and not ok else ""))


def _git(root, *argv):
    return subprocess.run(["git", "-C", root] + list(argv),
                          capture_output=True, text=True)


def _write(root, name, text):
    with open(os.path.join(root, name), "w") as f:
        f.write(text)


def _merge_head(root):
    return _git(root, "rev-parse", "--verify", "--quiet", "MERGE_HEAD").stdout.strip()


def _head_files(root):
    return set(_git(root, "ls-tree", "-r", "--name-only", "HEAD").stdout.split())


shared = os.path.join(_TMP, "shared")
os.makedirs(shared)

try:
    _git(shared, "init", "-q", "-b", "main")
    _git(shared, "config", "user.email", "t@t")
    _git(shared, "config", "user.name", "t")
    _write(shared, "base.txt", "base\n")
    _git(shared, "add", "-A")
    _git(shared, "commit", "-qm", "base")

    # evo/exp adds exp.txt; main adds main.txt — a clean, non-conflicting merge.
    _git(shared, "checkout", "-q", "-b", "evo/exp")
    _write(shared, "exp.txt", "experiment\n")
    _git(shared, "add", "-A")
    _git(shared, "commit", "-qm", "experiment change")
    exp_tip = _git(shared, "rev-parse", "HEAD").stdout.strip()
    _git(shared, "checkout", "-q", "main")
    _write(shared, "main.txt", "main\n")
    _git(shared, "add", "-A")
    _git(shared, "commit", "-qm", "main change")

    # Pause the merge exactly as a restart mid-merge leaves it: staged, no commit.
    r = _git(shared, "merge", "--no-commit", "--no-ff", "evo/exp")
    check("setup: merge paused (MERGE_HEAD == evo/exp tip)",
          _merge_head(shared) == exp_tip and r.returncode == 0,
          (r.returncode, r.stdout, r.stderr, _merge_head(shared), exp_tip))
    st = _git(shared, "status", "--porcelain").stdout
    check("setup: paused merge is staged-only",
          ev._paused_merge_rows(st.splitlines()) is True, st)

    # ---- (b) unstaged edit on top -> REFUSE naming the file, untouched ----
    with open(os.path.join(shared, "exp.txt"), "a") as f:
        f.write("unstaged sweep bait\n")
    rb = ev.merge("exp", self_flag=False, repo=shared)
    check("(b) unstaged edit refuses as DIRTY naming exp.txt",
          rb.get("ok") is False and "exp.txt" in str(rb.get("dirty"))
          and "DIRTY" in str(rb.get("error", "")), rb)
    check("(b) refusal leaves the paused merge untouched",
          _merge_head(shared) == exp_tip, rb)
    _git(shared, "checkout", "--", "exp.txt")  # drop the unstaged bait

    # ---- (c) untracked file on top -> REFUSE, untouched ----
    _write(shared, "stray.txt", "stray\n")
    rc = ev.merge("exp", self_flag=False, repo=shared)
    check("(c) untracked file refuses (ok False, paused merge untouched)",
          rc.get("ok") is False and _merge_head(shared) == exp_tip, rc)
    check("(c) refusal names the untracked file",
          "stray.txt" in str(rc.get("dirty")) or "stray.txt" in str(rc.get("error", "")), rc)
    os.remove(os.path.join(shared, "stray.txt"))

    # ---- (a) staged-only paused merge -> merge() commits it ----
    ra = ev.merge("exp", self_flag=False, repo=shared)
    check("(a) staged-only paused merge merges ok",
          ra.get("ok") is True, ra)
    check("(a) MERGE_HEAD is gone after the resume",
          not _merge_head(shared), ra)
    check("(a) both sides' files are in HEAD (exp.txt + main.txt + base.txt)",
          {"exp.txt", "main.txt", "base.txt"} <= _head_files(shared),
          _head_files(shared))
    check("(a) merged exp.txt carries no unstaged bait",
          open(os.path.join(shared, "exp.txt")).read() == "experiment\n",
          open(os.path.join(shared, "exp.txt")).read())
finally:
    shutil.rmtree(_TMP, ignore_errors=True)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
