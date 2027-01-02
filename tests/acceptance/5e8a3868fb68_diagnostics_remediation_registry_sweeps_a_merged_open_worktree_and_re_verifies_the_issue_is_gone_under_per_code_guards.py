#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (diagnostics remediation registry sweeps a merged-open worktree) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""5e8a3868fb68 — diagnostics remediation registry sweeps a merged-open worktree
and RE-VERIFIES the issue is gone, under per-code guards.

WHY (2026-12-31, operator): the worktree "close-on-merge" rule was only WRITTEN,
so nothing CLOSED a swapped-out WIP tree. The self-remediation watcher that
already restarts away a `service.stale` build is GENERALISED into a registry of
mechanically fixable classes: `service.stale` -> restart, and
`evo.merged_worktree_open` -> `repogit.sweep_worktrees`, then a re-collect that
must read the issue GONE. The module was renamed `stale_remediation` ->
`diagnostics_remediation` (the old name became a misnomer).

Contract pinned here:
  A  the registry carries BOTH classes; the merged class sweeps and re-verifies
     -> verdict `remediated`, the worktree is really gone, and a re-collect is clean;
  B  a sweep that does NOT clear the issue -> verdict `sweep_unverified` (the
     re-verify is real, not assumed);
  C  a non-registry issue is never acted on (verdict `clean`);
  D  the rename is complete (old module gone) and the env kill-switch works.

Deterministic: a throwaway git repo in a temp dir; no model, no network, no server.
Run: python3 tests/acceptance/5e8a3868fb68_*.py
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


from longrun.core import diagnostics as D              # noqa: E402
from longrun.core import diagnostics_remediation as DR  # noqa: E402
from longrun.core import repogit as RG                 # noqa: E402

_CFG = {"enabled": 1, "interval_secs": 30, "cooldown_secs": 600,
        "max_attempts": 3, "window_secs": 3600}

_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def _git(root, *args):
    e = dict(os.environ)
    e.update(_ENV)
    return subprocess.run(["git", "-C", root, *args], capture_output=True,
                          text=True, env=e)


_TMP = tempfile.mkdtemp(prefix="lr-5e8a-")
repo = os.path.join(_TMP, "r")
os.makedirs(repo, exist_ok=True)
_git(repo, "init", "-q", "-b", "main")
open(os.path.join(repo, "a.txt"), "w").write("base\n")
_git(repo, "add", "-A")
_git(repo, "commit", "-q", "-m", "base")

wt = os.path.join(_TMP, "merged")
_git(repo, "worktree", "add", wt, "-b", "evo/merged")
open(os.path.join(wt, "m.txt"), "w").write("m\n")
_git(wt, "add", "-A")
_git(wt, "commit", "-q", "-m", "m")
_git(repo, "merge", "--no-ff", "-q", "-m", "merge evo/merged", "evo/merged")


def _collect():
    return {"issues": D.worktree_issues(repo)}


with tempfile.TemporaryDirectory() as state_dir:
    # A) the merged worktree is swept and the issue re-verified gone
    r1 = DR.check_once(now=1000.0, data_dir=state_dir, collect_fn=_collect,
                       sweep_fn=lambda: RG.sweep_worktrees(repo, dry_run=False),
                       cfg=dict(_CFG))
    check("A1 the merged-open worktree is REMEDIATED (swept + re-verified)",
          r1.get("action") == "remediated" and "evo/merged" in (r1.get("removed") or []),
          r1)
    check("A2 the worktree directory is really gone", not os.path.isdir(wt), wt)
    check("A3 a fresh collect reads NO evo.merged_worktree_open",
          all(i.get("code") != "evo.merged_worktree_open" for i in D.worktree_issues(repo)))
    r2 = DR.check_once(now=1000.0, data_dir=state_dir, collect_fn=_collect,
                       sweep_fn=lambda: RG.sweep_worktrees(repo, dry_run=False),
                       cfg=dict(_CFG))
    check("A4 a clean pass reports clean (nothing to do)", r2.get("action") == "clean", r2)

    # B) a sweep that does NOT clear the issue is `sweep_unverified` (re-verify is real)
    wt2 = os.path.join(_TMP, "merged2")
    _git(repo, "worktree", "add", wt2, "-b", "evo/merged2")
    open(os.path.join(wt2, "n.txt"), "w").write("n\n")
    _git(wt2, "add", "-A")
    _git(wt2, "commit", "-q", "-m", "n")
    _git(repo, "merge", "--no-ff", "-q", "-m", "merge evo/merged2", "evo/merged2")
    r3 = DR.check_once(now=2000.0, data_dir=state_dir, collect_fn=_collect,
                       sweep_fn=lambda: {"ok": True, "removed": []},
                       cfg=dict(_CFG))
    check("B1 a no-op sweep leaves the issue -> `sweep_unverified`",
          r3.get("action") == "sweep_unverified", r3)

with tempfile.TemporaryDirectory() as state_dir:
    # C) a non-registry issue is never acted on
    r4 = DR.check_once(now=1000.0, data_dir=state_dir,
                       collect_fn=lambda: {"issues": [{"code": "config.invalid"}]},
                       sweep_fn=lambda: {"ok": True, "removed": ["should-not-run"]},
                       cfg=dict(_CFG))
    check("C1 an unregistered issue is never acted on", r4.get("action") == "clean", r4)

# D) rename complete + kill-switch works + registry shape
_SRC = open(os.path.join(REPO, "src", "longrun", "core", "diagnostics_remediation.py"),
            encoding="utf-8").read()
check("D1 the registry declares BOTH mechanically fixable classes",
      '"service.stale"' in _SRC and '"evo.merged_worktree_open"' in _SRC)
check("D2 the restart class still goes through the ONE restart owner",
      "_restart.schedule_restart" in _SRC and "force=True" in _SRC)
check("D3 the sweep class calls repogit.sweep_worktrees",
      "sweep_worktrees" in _SRC)
check("D4 the old `stale_remediation` module is GONE (no compat re-export)",
      not os.path.exists(os.path.join(REPO, "src", "longrun", "core",
                                      "stale_remediation.py")))
os.environ["LONGRUN_DIAGNOSTICS_REMEDIATION"] = "0"
check("D5 the env kill-switch turns the watcher off", DR._env_disabled() is True)
os.environ["LONGRUN_DIAGNOSTICS_REMEDIATION"] = "1"
os.environ.pop("LONGRUN_STALE_REMEDIATION", None)
check("D6 with the switch on the watcher is armed", DR._env_disabled() is False)
del os.environ["LONGRUN_DIAGNOSTICS_REMEDIATION"]

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
