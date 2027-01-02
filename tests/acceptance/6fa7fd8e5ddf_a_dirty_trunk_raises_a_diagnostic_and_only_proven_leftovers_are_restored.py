#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a DIRTY trunk raises a diagnostic; only proven leftovers are restored.) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""6fa7fd8e5ddf — a DIRTY trunk raises a diagnostic; only proven leftovers are restored.

WHY (autodebug 20270102-0620, filed by the Architect 2027-01-02): two plain
`git merge` commits (da4d3115, 031c692f) bypassed `evolve.merge`, so the derived
sync it normally commits was left as THREE modified tracked files in the shared
checkout (`README.md`, `docs/ARCHITECTURE.md`,
`docs/diagrams/longrun-architecture-inventory.html`) and `self.info` read
`1.3.4+g031c692f.dirty` — while `diagnostics.collect()` said total 0. Nothing
OBSERVED a dirty trunk, so the state could sit there for ever and every later
merge deadlocked on its DIRTY pre-gate.

Locked here:
  A a clean repo yields NO `evo.trunk_dirty`;
  B a modified tracked file raises ONE `evo.trunk_dirty` warning that NAMES the
    file and the remedy (`restore_trunk`), on the diagnostics panel;
  C an UNTRACKED file is NOT a dirty trunk (nobody's leftover to guess about);
  D `worktree_issues()` carries the finding (the check the collector runs);
  E the remedy (`diagnostics_remediation`) drops a PROVEN leftover through
    `restore_trunk` and re-verifies it GONE (verdict `remediated`);
  F the remedy REFUSES a path with UNIQUE edits and leaves it untouched —
    uncommitted work is never dropped by a diagnostic;
  G the code is registered in the remediation registry and declared once.

Deterministic: throwaway git repos in a temp dir; no model, no network, no server.
Run: python3 tests/acceptance/6fa7fd8e5ddf_*.py
"""
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.core import diagnostics as D               # noqa: E402
from longrun.core import diagnostics_remediation as DR  # noqa: E402

_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}

_CFG = {"enabled": 1, "interval_secs": 30, "cooldown_secs": 600,
        "max_attempts": 3, "window_secs": 3600}


def _git(root, *args):
    e = dict(os.environ)
    e.update(_ENV)
    return subprocess.run(["git", "-C", root, *args], capture_output=True,
                          text=True, env=e)


def _repo(name):
    root = os.path.join(tempfile.mkdtemp(prefix="lr-6fa7-"), name)
    os.makedirs(root, exist_ok=True)
    _git(root, "init", "-q", "-b", "main")
    open(os.path.join(root, "a.txt"), "w").write("base\n")
    open(os.path.join(root, "b.txt"), "w").write("b\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base")
    return root


# ---- A: a clean repo is silent -----------------------------------------------
clean = _repo("clean")
check("A a clean repo yields NO evo.trunk_dirty",
      D.trunk_dirty_issues(clean) == [], D.trunk_dirty_issues(clean))

# ---- B: a modified tracked file raises ONE warning naming the file ----------
dirty = _repo("dirty")
open(os.path.join(dirty, "a.txt"), "w").write("changed\n")
_issues = D.trunk_dirty_issues(dirty)
check("B1 exactly ONE evo.trunk_dirty warning", len(_issues) == 1, _issues)
check("B2 it names the dirty file and says the remedy",
      bool(_issues) and "a.txt" in (_issues[0].get("message") or "")
      and "restore_trunk" in (_issues[0].get("message") or ""), _issues)
check("B3 it is a WARNING on the diagnostics panel",
      bool(_issues) and _issues[0].get("severity") == "warning"
      and _issues[0].get("panel") == "diagnostics", _issues[:1])

# ---- C: an untracked file is NOT a dirty trunk ------------------------------
untracked = _repo("untracked")
open(os.path.join(untracked, "notes.txt"), "w").write("scratch\n")
check("C an untracked file is not a dirty trunk",
      D.trunk_dirty_issues(untracked) == [], D.trunk_dirty_issues(untracked))

# ---- D: worktree_issues() carries the finding -------------------------------
_wt = [i.get("code") for i in D.worktree_issues(dirty)]
check("D worktree_issues() carries evo.trunk_dirty", "evo.trunk_dirty" in _wt, _wt)

# ---- E: the remedy drops a PROVEN leftover and re-verifies it gone ----------
# a leftover byte-identical to the integration branch is provably not unique work
open(os.path.join(dirty, "a.txt"), "w").write("base\n")
_git(dirty, "add", "-A")
_git(dirty, "commit", "-q", "-m", "second")
open(os.path.join(dirty, "b.txt"), "w").write("b\n")
# the file matches the branch (= HEAD) but is uncommitted? make it a real leftover:
open(os.path.join(dirty, "b.txt"), "w").write("base-b\n")   # differs -> unique


def _collect():
    return {"issues": D.trunk_dirty_issues(dirty)}


with tempfile.TemporaryDirectory() as state_dir:
    # F) unique edits: the remedy refuses, the file survives
    r_ref = DR.check_once(now=1000.0, data_dir=state_dir, collect_fn=_collect,
                          restore_fn=lambda: {"ok": False, "restored": [],
                                              "refused": ["b.txt"],
                                              "error": "unique edits"},
                          cfg=dict(_CFG))
    check("F1 the remedy refuses a path with UNIQUE edits",
          r_ref.get("action") == "restore_refused", r_ref)
    check("F2 the refused file is untouched on disk",
          open(os.path.join(dirty, "b.txt")).read() == "base-b\n")

with tempfile.TemporaryDirectory() as state_dir:
    # E) a dirty tracked file the remedy restores: re-collect must read clean
    open(os.path.join(dirty, "b.txt"), "w").write("dirty-again\n")   # differs from HEAD
    check("E0 the fixture really is dirty before the remedy",
          len(D.trunk_dirty_issues(dirty)) == 1, D.trunk_dirty_issues(dirty))

    def _restore():
        _git(dirty, "checkout", "HEAD", "--", "b.txt")
        return {"ok": True, "restored": ["b.txt"], "refused": [], "dirty": ["b.txt"]}

    r1 = DR.check_once(now=2000.0, data_dir=state_dir, collect_fn=_collect,
                       restore_fn=_restore, cfg=dict(_CFG))
    check("E1 the remedy restores the proven leftover and re-verifies it GONE",
          r1.get("action") == "remediated" and "b.txt" in (r1.get("restored") or []),
          r1)
    check("E2 a fresh collect reads NO evo.trunk_dirty",
          D.trunk_dirty_issues(dirty) == [], D.trunk_dirty_issues(dirty))

# ---- H: a LINKED worktree is NEVER flagged (review: critical false positive) ---
_wt_root = os.path.join(tempfile.mkdtemp(prefix="lr-6fa7-wt-"), "linked")
_git(dirty, "worktree", "add", _wt_root, "-b", "evo/dirty-wt")
open(os.path.join(_wt_root, "a.txt"), "w").write("wip\n")   # normal WIP dirt
check("H a linked WORKTREE with WIP is never flagged evo.trunk_dirty",
      D.trunk_dirty_issues(_wt_root) == [], D.trunk_dirty_issues(_wt_root))
# and the MAIN checkout of the same repo still IS (the fixture's own dirt)
open(os.path.join(dirty, "b.txt"), "w").write("main-dirt\n")
check("H2 the MAIN checkout of that repo is still flagged",
      len(D.trunk_dirty_issues(dirty)) == 1, D.trunk_dirty_issues(dirty))

# ---- I: the REAL restore_trunk refuses UNIQUE edits --------------------------
from longrun.core import evolution as EVO  # noqa: E402
_uniq = _repo("unique")
open(os.path.join(_uniq, "a.txt"), "w").write("unique-edit\n")
# restore_trunk has no repo argument: point the ONE repo resolver at the fixture
_prev_repo = os.environ.get("LONGRUN_EVO_REPO")
os.environ["LONGRUN_EVO_REPO"] = _uniq
try:
    _r = EVO.restore_trunk("main")
finally:
    if _prev_repo is None:
        os.environ.pop("LONGRUN_EVO_REPO", None)
    else:
        os.environ["LONGRUN_EVO_REPO"] = _prev_repo
check("I1 the real restore_trunk REFUSES a path with unique edits",
      _r.get("ok") is False and "a.txt" in (_r.get("refused") or []), _r)
check("I2 the unique edit survives untouched on disk",
      open(os.path.join(_uniq, "a.txt")).read() == "unique-edit\n")

# ---- G: registry + wiring ----------------------------------------------------
check("G1 the remediation registry carries evo.trunk_dirty -> restore_trunk",
      "evo.trunk_dirty" in DR._REGISTRY
      and DR._REGISTRY["evo.trunk_dirty"].get("verify") == "immediate",
      list(DR._REGISTRY))
_src = open(os.path.join(REPO, "src", "longrun", "core", "diagnostics.py"),
            encoding="utf-8").read()
check("G2 the code is declared once in the diagnostics source",
      _src.count('"evo.trunk_dirty"') == 1, _src.count('"evo.trunk_dirty"'))
check("G3 worktree_issues() calls trunk_dirty_issues",
      "trunk_dirty_issues(root)" in _src)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
