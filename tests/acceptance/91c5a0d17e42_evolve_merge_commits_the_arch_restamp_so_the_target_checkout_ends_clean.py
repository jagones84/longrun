#!/usr/bin/env python3
# REPIN-LOG 2027-01-01 sha256=259735830a5adfda18a56f601ae6ee8863fdc75c1d74af91e47e9e26479c4638 checks=20 justification: Operator order 2027-01-01 (cut the re-stamp bureaucracy): a refresh whose only delta is the arch-stamp no longer mints a follow-up commit; config/docs.yaml always tolerated 20 commits of stamp lag. Case A no longer asserts stamp-exactness (old A3-A7); the pin keeps its original guarantee — the shared checkout ends CLEAN, content current, no merge left open. The new gate is pinned by efba366a3d6c.
"""91c5a0d17e42 — evolve.merge LANDS the arch re-stamp, so the trunk ends CLEAN.

WHY (autodebug 20261231-1705): after merging agentic-metrics-rollup (cf09e641)
the SHARED checkout was DIRTY with 6 modified generated files, the committed
docs carried the PRE-merge arch-stamp (`03a93b52`) while only the uncommitted
working copy named the merge commit, and the service version read
`1.3.4+gcf09e641.dirty`. Cause: `_run_arch_sync` regenerates while HEAD is
still the pre-merge tip (the merge is staged `--no-commit`), so the merge
commit's stamp names the commit BEHIND it, and the only way to refresh it was
a hand regeneration in the shared checkout — which is what dirtied it.

The merge now regenerates ONCE MORE at the merge commit and COMMITS that
refresh as a follow-up on the target branch (the shape the branch re-stamp
commits already use). This pin is the ratchet:
  A  a pin-adding SELF branch merges → the target checkout is CLEAN
     (`git status --porcelain` empty), a follow-up commit sits on top of the
     2-parent merge commit, and the docs' arch-stamp names the MERGE commit;
  B  a failing generator still aborts the merge with nothing landed;
  C  a GENERIC target gains no follow-up commit (its generator never runs);
  D  an already-up-to-date re-merge mints no commit and stays clean.

2027-01-01 REPIN (operator order; justification in the REPIN-LOG): the
operator cut the re-stamp bureaucracy — a refresh whose only delta is the
stamp itself no longer mints a follow-up commit (the docs config always
allowed 20 commits of lag: "refreshed after SUBSTANTIAL changes, not every
merge"). Case A therefore no longer asserts stamp-exactness (old A3–A7);
what this pin still guarantees is its ORIGINAL defect: the shared checkout
ends CLEAN (A2), the inventory content is current (A8), and no merge is
left open. The gate itself — skip under the cap, content always in, cap
forces the stamp — is pinned by efba366a3d6c. The filename keeps its
original slug: pin ids are stable identifiers, the log carries the change.

Deterministic: no server, no model, no network. Throwaway repos under /tmp.
Run: python3 tests/acceptance/91c5a0d17e42_evolve_merge_commits_the_arch_restamp_so_the_target_checkout_ends_clean.py
"""
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="arch-restamp-")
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


# The fixture generator mirrors the REAL contract where it matters here: it
# derives the derived doc set from the tree AND stamps it with the CURRENT HEAD
# (shipped scripts/arch_inventory.py does the same), so a regeneration run at the
# merge commit produces a DIFFERENT stamp than the one run on the staged merge.
FIXTURE_GEN = '''#!/usr/bin/env python3
import glob
import os
import subprocess

root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
n = len(glob.glob(os.path.join(root, "tests", "acceptance", "*.py")))
sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=root,
                     capture_output=True, text=True).stdout.strip() or "unknown"
with open(os.path.join(root, "docs", "ARCHITECTURE.md"), "w", encoding="utf-8") as f:
    f.write("# fixture arch\\n\\n<!-- arch-stamp: commit=%s date=2026-12-31 -->\\n\\npins=%d\\n"
            % (sha, n))
os.makedirs(os.path.join(root, "docs", "diagrams"), exist_ok=True)
with open(os.path.join(root, "docs", "diagrams",
                       "longrun-architecture-inventory.html"), "w",
          encoding="utf-8") as f:
    f.write("<!DOCTYPE html>\\n<!-- arch-stamp: commit=%s date=2026-12-31 -->\\n"
            "<html>pins=%d</html>\\n" % (sha, n))
'''
BROKEN_GEN = "import sys\nprint('arch boom', file=sys.stderr)\nsys.exit(3)\n"

# Succeeds once (the merge's own sync), then FAILS: the re-stamp follow-up cannot
# run. The counter lives OUTSIDE the repo — an untracked file inside it would
# itself dirty the checkout this pin asserts clean.
FLAKY_GEN = '''#!/usr/bin/env python3
import glob
import os
import subprocess
import sys

root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
counter = os.environ.get("FLAKY_GEN_COUNTER") or ""
if counter:
    n = int(open(counter).read().strip() or "0") if os.path.exists(counter) else 0
    n += 1
    open(counter, "w").write(str(n))
    if n > 1:
        # Write THEN fail: the re-stamp really does dirty the derived docs, so the
        # rollback under test has something to undo (a generator that failed
        # without touching a file would prove nothing about _drop_arch_refresh).
        with open(os.path.join(root, "docs", "ARCHITECTURE.md"), "a",
                  encoding="utf-8") as f:
            f.write("\\n<!-- half-regenerated by the failing run -->\\n")
        with open(os.path.join(root, "docs", "diagrams",
                               "longrun-architecture-inventory.html"), "a",
                  encoding="utf-8") as f:
            f.write("<!-- half-regenerated -->\\n")
        print("arch boom on run %d" % n, file=sys.stderr)
        sys.exit(4)
pins = len(glob.glob(os.path.join(root, "tests", "acceptance", "*.py")))
sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=root,
                     capture_output=True, text=True).stdout.strip() or "unknown"
with open(os.path.join(root, "docs", "ARCHITECTURE.md"), "w", encoding="utf-8") as f:
    f.write("# fixture arch\\n\\n<!-- arch-stamp: commit=%s date=2026-12-31 -->\\n\\npins=%d\\n"
            % (sha, pins))
with open(os.path.join(root, "docs", "diagrams",
                       "longrun-architecture-inventory.html"), "w",
          encoding="utf-8") as f:
    f.write("<!DOCTYPE html>\\n<!-- arch-stamp: commit=%s date=2026-12-31 -->\\n"
            "<html>pins=%d</html>\\n" % (sha, pins))
'''


def _mk_repo(name, generator=FIXTURE_GEN):
    """A fixture SELF repo: one acceptance pin, one derived generated doc set."""
    repo = os.path.join(TMP, name)
    os.makedirs(os.path.join(repo, "src", "longrun"))
    os.makedirs(os.path.join(repo, "tests", "acceptance"))
    _git(repo, "init", "-q", "-b", "Experimental-Refactor")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    _write(repo, "src/longrun/m.py", "v=1\n")
    _write(repo, "tests/battery.sh", 'NON_TESTS=""\nSLOW_TESTS=""\n')
    _write(repo, "tests/acceptance/a.py", "x=1\n")
    if generator is not None:
        _write(repo, "scripts/arch_inventory.py", generator)
    _write(repo, "docs/ARCHITECTURE.md",
           "# fixture arch\n\n<!-- arch-stamp: commit=aaaa111 date=2026-12-31 -->\n\npins=1\n")
    _write(repo, "docs/diagrams/longrun-architecture-inventory.html",
           "<!DOCTYPE html>\n<!-- arch-stamp: commit=aaaa111 date=2026-12-31 -->\n"
           "<html>pins=1</html>\n")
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


def _porcelain(repo):
    return _git(repo, "status", "--porcelain").stdout.strip()


def _show(repo, spec):
    return _git(repo, "show", spec).stdout


def _merge_head(repo):
    return _git(repo, "rev-parse", "--verify", "--quiet",
                "MERGE_HEAD").returncode == 0


# ---- A: the merge LANDS the re-stamp; the target checkout ends CLEAN --------
repo = _mk_repo("restamp")
_branch(repo, "archrestamp", _add_pin)
_env(repo)
out = ev.merge("archrestamp")
check("A1 a pin-adding branch merges ok", bool(out.get("ok")), out.get("error"))
check("A2 the target checkout is CLEAN (nothing left uncommitted)",
      _porcelain(repo) == "", _porcelain(repo))

_mc = out.get("merge_commit") or ""
_ac = out.get("arch_commit") or ""
_head_sha = _head(repo)
check("A3 the verdict declares the stamp-only skip and mints NO arch commit",
      bool(out.get("arch_restamp_skipped")) and not _ac, out)
check("A4 HEAD is the merge commit itself (no follow-up on top)",
      bool(_mc) and _head_sha.startswith(_mc), (_mc, _head_sha))
_subj = _git(repo, "log", "-1", "--format=%s", _head_sha).stdout.strip()
check("A5 HEAD's subject is the merge, not a re-stamp",
      _subj.startswith("merge(evo): integrate"), _subj)
_parents = _git(repo, "log", "-1", "--format=%P", _head_sha).stdout.split()
check("A6 HEAD is the real 2-parent merge commit",
      len(_parents) == 2, (_parents, _mc))
_doc = _show(repo, "HEAD:docs/ARCHITECTURE.md")
import re as _re  # noqa: E402
_stamp = (_re.search(r"arch-stamp: commit=([0-9a-f]+)", _doc) or [None, ""])[1]
_lag = _git(repo, "rev-list", "--count", "%s..HEAD" % _stamp).stdout.strip() \
    if _stamp else "?"
check("A7 the committed arch-stamp lags HEAD within the tolerated 20",
      bool(_stamp) and _lag.isdigit() and int(_lag) <= 20,
      (_stamp, _lag))
check("A8 the regenerated inventory still matches the merged tree (pins=2)",
      "pins=2" in _doc
      and "pins=2" in _show(repo,
                             "HEAD:docs/diagrams/longrun-architecture-inventory.html"),
      _doc)
check("A9 the branch pin landed and no merge is left open",
      "y=1" in _show(repo, "HEAD:tests/acceptance/b.py")
      and not _merge_head(repo), _porcelain(repo))

# ---- D: an already-integrated re-merge mints no commit and stays clean -----
_head_a = _head(repo)
out_d = ev.merge("archrestamp")
check("D1 re-merging an integrated branch is ok, mints NO commit, tree clean",
      bool(out_d.get("ok")) and _head(repo) == _head_a
      and _porcelain(repo) == "" and not _merge_head(repo), out_d)

# ---- B: a failing generator still aborts the merge, nothing landed ---------
repo = _mk_repo("broken", generator=BROKEN_GEN)
_branch(repo, "archbroken", _add_pin)
_env(repo)
_head0 = _head(repo)
out = ev.merge("archbroken")
check("B1 a failing generator fails the merge, naming the arch sync",
      out.get("ok") is False and "arch sync" in str(out.get("error") or ""), out)
check("B2 HEAD unchanged, tree clean, no MERGE_HEAD left behind",
      _head(repo) == _head0 and _porcelain(repo) == ""
      and not _merge_head(repo), _porcelain(repo))

# ---- C: a GENERIC target gains no follow-up commit ------------------------
repo = _mk_repo("generic", generator=BROKEN_GEN)
_branch(repo, "archgeneric", _add_pin)
_env(repo)
out = ev.merge("archgeneric", self_flag=False, repo=repo)
check("C1 a generic merge succeeds and reports NO arch step",
      bool(out.get("ok")) and "arch_sync" not in out
      and "arch_commit" not in out, out)
_n = len(_git(repo, "log", "--format=%H").stdout.split())
check("C2 the generic target got exactly the merge commit (no follow-up) "
      "and stays clean",
      _n == 3 and _porcelain(repo) == "", (_n, _porcelain(repo)))

# ---- E: the merge LANDED but the re-stamp cannot run -> clean tree + declared --
repo = _mk_repo("flaky", generator=FLAKY_GEN)
_branch(repo, "archflaky", _add_pin)
_env(repo)
os.environ["FLAKY_GEN_COUNTER"] = os.path.join(TMP, "flaky-count")
out = ev.merge("archflaky")
os.environ.pop("FLAKY_GEN_COUNTER", None)
check("E1 the merge STILL lands when only the re-stamp fails",
      bool(out.get("ok")) and bool(out.get("merge_commit")), out)
check("E2 the failed re-stamp is DECLARED in the verdict, not swallowed",
      bool(out.get("arch_restamp_error")) and "arch_commit" not in out,
      out.get("arch_restamp_error"))
check("E3 the checkout is CLEAN anyway (a failed refresh is reverted, never left dirty)",
      _porcelain(repo) == "", _porcelain(repo))
check("E3b the half-regenerated content is GONE from the committed doc",
      "half-regenerated" not in open(os.path.join(repo, "docs", "ARCHITECTURE.md"),
                                     encoding="utf-8").read(), "")
_subj_e = _git(repo, "log", "-1", "--format=%s").stdout.strip()
check("E4 HEAD is the merge commit, no follow-up minted on a failed refresh",
      _subj_e.startswith("merge(evo): integrate archflaky"), _subj_e)

import shutil as _shutil  # noqa: E402
_shutil.rmtree(TMP, ignore_errors=True)
print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
