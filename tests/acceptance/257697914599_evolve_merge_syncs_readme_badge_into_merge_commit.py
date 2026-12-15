#!/usr/bin/env python3
"""257697914599 — evolve merge syncs the README badge INTO the merge commit.

WHY (2026-12-15): README's test count is DERIVED — tracked `tests/acceptance`
pins minus the battery exclusions, computed by `tests/badge_sync.py` — but it
was only ever synced by hand, in a follow-up worktree, AFTER a merge landed.
Every merge that added a pin therefore landed a stale badge and reddened the
count pin (85d1f310d7b0 C1/C2) until someone edited two numbers. Measured
again the day this was written: trunk badge 1675, measured count 1676.

The merge now does it itself: `merge --no-ff --no-commit`, run badge_sync
against the merged INDEX (the branch's new tests are already tracked there, so
the count is the merged count), stage README if it changed, commit with the
same merge message. SELF target only, and only when README.md +
tests/badge_sync.py are tracked — a generic target never executes a same-named
file. A badge failure aborts the merge like a conflict: tree untouched.

Behavioural, in throwaway repos with the REAL badge_sync.py copied in:
  A  stale trunk badge + a branch adding a pin -> the merge COMMIT itself
     carries the true count (badge + prose), a real 2-parent merge, clean tree;
  B  a broken badge_sync -> merge aborted, HEAD/tree/README unchanged;
  C  a real --no-commit conflict (merge-tree dry-run forced unavailable, the
     ancient-git fallthrough) -> classify/abort path, tree unchanged;
  D  a GENERIC target with a (broken) same-named badge_sync.py merges fine
     and never runs it;
  E  re-merging an already-merged branch mints NO commit ("already up to
     date" leaves no MERGE_HEAD, so no badge sync and no commit).

No model, no network, no server. Run:
  python3 tests/acceptance/257697914599_evolve_merge_syncs_readme_badge_into_merge_commit.py
"""
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="badge-merge-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_DATA_HOME"] = os.path.join(TMP, "home")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
for _d in ("data", "home", "cfg"):
    os.makedirs(os.path.join(TMP, _d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import evolution as ev  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def _git(root, *argv):
    return subprocess.run(["git", "-C", root] + list(argv),
                          capture_output=True, text=True)


def _write(root, rel, text):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


# The REAL script, copied into the fixture: the pin proves the mechanism with
# the shipped counter, not with a stub that could drift from it.
REAL_BADGE = open(os.path.join(REPO, "tests", "badge_sync.py"),
                  encoding="utf-8").read()
BROKEN_BADGE = "import sys\nprint('badge boom', file=sys.stderr)\nsys.exit(3)\n"


def _mk_repo(name, badge=REAL_BADGE, badge_count=7):
    """A fixture SELF repo: 1 acceptance pin, a deliberately STALE badge (7)."""
    repo = os.path.join(TMP, name)
    os.makedirs(os.path.join(repo, "src", "longrun"))
    os.makedirs(os.path.join(repo, "tests", "acceptance"))
    _git(repo, "init", "-q", "-b", "Experimental-Refactor")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    _write(repo, "src/longrun/m.py", "v=1\n")
    _write(repo, "tests/battery.sh", 'NON_TESTS=""\nSLOW_TESTS=""\n')
    _write(repo, "tests/acceptance/a.py", "x=1\n")
    if badge is not None:
        _write(repo, "tests/badge_sync.py", badge)
    _write(repo, "README.md",
           "# fixture\n\n"
           "![battery](https://img.shields.io/badge/battery-%d%%2F%d%%20tests-blue)\n\n"
           "The suite is %d/%d tests.\n"
           % (badge_count, badge_count, badge_count, badge_count))
    _write(repo, "notes.txt", "line1\nline3\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    _git(repo, "branch", "master")
    return repo


def _branch(repo, name, mutate):
    wt = os.path.join(TMP, name + "-wt")
    r = _git(repo, "worktree", "add", "-q", "-b", "evo/" + name, wt,
             "Experimental-Refactor")
    assert r.returncode == 0, r.stderr
    mutate(wt)
    _git(wt, "add", "-A")
    _git(wt, "commit", "-qm", "evo(%s): fixture change" % name)
    return wt


def _add_pin(wt):
    _write(wt, "tests/acceptance/b.py", "y=1\n")


def _env(repo):
    os.environ["LONGRUN_EVO_REPO"] = repo
    os.environ["LONGRUN_EVO_ROOT"] = os.path.join(TMP, "evo-root")
    os.environ["LONGRUN_EVO_BASE"] = "Experimental-Refactor"
    os.environ["LONGRUN_EVO_MERGE"] = "Experimental-Refactor"
    os.environ["LONGRUN_EVO_ENABLED"] = "1"


def _head(repo):
    return _git(repo, "rev-parse", "HEAD").stdout.strip()


def _clean(repo):
    return _git(repo, "status", "--porcelain").stdout.strip() == ""


def _merge_head(repo):
    return _git(repo, "rev-parse", "--verify", "--quiet",
                "MERGE_HEAD").returncode == 0


def _show(repo, spec):
    return _git(repo, "show", spec).stdout


# ---- A: the badge lands true IN the merge commit -----------------------------
repo = _mk_repo("happy")
_branch(repo, "badgehappy", _add_pin)
_env(repo)
out = ev.merge("badgehappy")
check("A1 a pin-adding branch merges ok", bool(out.get("ok")), out.get("error"))
_readme = _show(repo, "HEAD:README.md")
check("A2 the merged README badge carries the MERGED count (2, not stale 7)",
      "battery-2%2F2%20tests" in _readme, _readme)
check("A3 the merged README prose carries the same count",
      "The suite is 2/2 tests" in _readme, _readme)
_parents = _git(repo, "log", "-1", "--format=%P").stdout.split()
_subject = _git(repo, "log", "-1", "--format=%s").stdout.strip()
check("A4 HEAD is a real 2-parent merge commit with the merge message",
      len(_parents) == 2
      and _subject.startswith("merge(evo): integrate badgehappy"), _subject)
_diff = _git(repo, "diff", "HEAD^1", "HEAD", "--", "README.md").stdout
check("A5 the badge fix is IN the merge commit (not a follow-up)",
      "+![battery]" in _diff and "battery-2%2F2" in _diff, _diff)
check("A6 the branch pin landed and the tree is clean, no merge left open",
      "y=1" in _show(repo, "HEAD:tests/acceptance/b.py")
      and _clean(repo) and not _merge_head(repo))
check("A7 the verdict reports the badge step",
      "badge updated to 2 tests" in str(out.get("badge_sync") or ""), out)

# ---- E: re-merging the merged branch mints no commit -------------------------
_head_a = _head(repo)
out_e = ev.merge("badgehappy")
check("E1 already-up-to-date re-merge is ok and mints NO commit",
      bool(out_e.get("ok")) and _head(repo) == _head_a and _clean(repo)
      and not _merge_head(repo), out_e)

# ---- B: a broken badge_sync aborts the merge, tree untouched -----------------
repo = _mk_repo("broken", badge=BROKEN_BADGE)
_branch(repo, "badgebroken", _add_pin)
_env(repo)
_head0 = _head(repo)
out = ev.merge("badgebroken")
check("B1 a failing badge_sync fails the merge, naming the badge",
      out.get("ok") is False and "badge" in str(out.get("error") or "").lower(),
      out.get("error"))
check("B2 HEAD unchanged, tree clean, no MERGE_HEAD left behind",
      _head(repo) == _head0 and _clean(repo) and not _merge_head(repo))
check("B3 README and suite are exactly as before (nothing half-landed)",
      "battery-7%2F7%20tests" in _show(repo, "HEAD:README.md")
      and _git(repo, "show", "HEAD:tests/acceptance/b.py").returncode != 0)

# ---- C: a real --no-commit conflict still classifies + aborts ----------------
repo = _mk_repo("clash")


def _clash_side(wt):
    _write(wt, "notes.txt", "line1\nBRANCH\nline3\n")
    _add_pin(wt)


_branch(repo, "badgeclash", _clash_side)
_write(repo, "notes.txt", "line1\nTRUNK\nline3\n")
_git(repo, "commit", "-aqm", "trunk edit")
_env(repo)
_head0 = _head(repo)
_orig_git = ev._git


def _no_merge_tree(args, cwd=None, timeout=60):
    # Force the ancient-git fallthrough so the REAL merge (not the merge-tree
    # dry-run gate) meets the conflict: --no-commit leaves MERGE_HEAD, and the
    # existing classify/abort path must still leave the tree untouched.
    if args and args[0] == "merge-tree":
        return {"ok": False, "code": 2, "out": "",
                "err": "merge-tree unavailable (pin)"}
    return _orig_git(args, cwd, timeout)


ev._git = _no_merge_tree
try:
    out = ev.merge("badgeclash")
finally:
    ev._git = _orig_git
check("C1 a real conflict reports `conflict` plus the clashing file",
      out.get("ok") is False
      and "conflict" in str(out.get("error") or "").lower()
      and "notes.txt" in (out.get("conflicts") or []), out)
check("C2 the conflicted merge was aborted: HEAD/tree untouched, no MERGE_HEAD",
      _head(repo) == _head0 and _clean(repo) and not _merge_head(repo)
      and open(os.path.join(repo, "notes.txt"), encoding="utf-8").read()
      == "line1\nTRUNK\nline3\n")

# ---- D: a GENERIC target never executes a same-named badge_sync.py -----------
repo = _mk_repo("generic", badge=BROKEN_BADGE)
_branch(repo, "badgegeneric", _add_pin)
_env(repo)
out = ev.merge("badgegeneric", self_flag=False, repo=repo)
check("D1 a generic merge succeeds despite the broken same-named script",
      bool(out.get("ok")), out.get("error"))
check("D2 the generic README was NOT synced and no badge step is reported",
      "battery-7%2F7%20tests" in _show(repo, "HEAD:README.md")
      and "badge_sync" not in out and _clean(repo), out)

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
