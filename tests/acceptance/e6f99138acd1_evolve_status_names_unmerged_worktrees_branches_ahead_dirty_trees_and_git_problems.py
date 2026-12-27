#!/usr/bin/env python3
"""e6f99138acd1 — `evolve{status}` NAMES the git problems a green summary hid.

Operator 2026-12-28: `status` described the evolution machinery but said nothing
about work git was carrying that the integration line did not have, so an agent
read a green status and never learned a worktree was dirty, a branch was ahead or
a branch was unmerged. `evolution.git_problems()` REUSES the ONE ownership table
(`repogit.worktrees_report`) and the ONE unmerged-branch read
(`repogit.unmerged_branches`); `status()` carries it under `git` and appends a git
line to `stdout`.

Pins:
  A  a worktree ahead of the target, and dirty, is reported under both `ahead`
     and `dirty`;
  B  its branch is listed in `unmerged_branches`;
  C  `problems` names them and `clean` is False;
  D  `status()` carries the same `git` block and `stdout` names the problems;
  E  an absent/non-git repo returns ok:false with empty lists (never raises).

Deterministic and offline: a throwaway git repo, no model, no network, no server.
Run: python3 tests/acceptance/e6f99138acd1_..._problems.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_TMP = tempfile.mkdtemp(prefix="sf-evo-git-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(_TMP, "data")
os.environ["LONGRUN_DATA_HOME"] = os.path.join(_TMP, "home")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_TMP, "cfg")
for _d in ("data", "home", "cfg"):
    os.makedirs(os.path.join(_TMP, _d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def _git(root, *argv):
    return subprocess.run(["git", "-C", root] + list(argv),
                          capture_output=True, text=True)


def _mk_repo(path):
    os.makedirs(path, exist_ok=True)
    _git(path, "init", "-q", "-b", "main")
    _git(path, "config", "user.email", "t@t")
    _git(path, "config", "user.name", "t")
    with open(os.path.join(path, "f.txt"), "w") as f:
        f.write("base\n")
    _git(path, "add", "-A")
    _git(path, "commit", "-qm", "base")
    return path


from longrun.core import evolution as ev          # noqa: E402

try:
    repo = _mk_repo(os.path.join(_TMP, "repo"))
    wt = os.path.join(_TMP, "wt-feat")
    _git(repo, "worktree", "add", "-q", "-b", "feat", wt, "main")
    # a COMMIT on the branch (ahead) ...
    with open(os.path.join(wt, "g.txt"), "w") as f:
        f.write("work\n")
    _git(wt, "add", "-A")
    _git(wt, "commit", "-qm", "feat work")
    # ... and an UNCOMMITTED file (dirty)
    with open(os.path.join(wt, "wip.txt"), "w") as f:
        f.write("wip\n")

    gp = ev.git_problems(repo)
    check("A1 a worktree ahead of the target is reported",
          gp.get("ok") is True
          and any(r.get("branch") == "feat" for r in gp.get("ahead", [])), gp.get("ahead"))
    check("A2 a dirty worktree is reported",
          any(r.get("branch") == "feat" for r in gp.get("dirty", [])), gp.get("dirty"))
    check("B1 the branch is listed as unmerged",
          any(r.get("branch") == "feat" for r in gp.get("unmerged_branches", [])),
          gp.get("unmerged_branches"))
    check("C1 problems names them and clean is False",
          bool(gp.get("problems")) and gp.get("clean") is False, gp.get("problems"))

    st = ev.status(self_flag=False, repo=repo)
    check("D1 status carries the git block",
          isinstance(st.get("git"), dict)
          and any(r.get("branch") == "feat" for r in st["git"].get("ahead", [])),
          st.get("git"))
    check("D2 status.stdout names the git problems",
          "git:" in str(st.get("stdout", "")), st.get("stdout"))

    bad = ev.git_problems(os.path.join(_TMP, "nope"))
    check("E1 an absent repo returns ok:false with empty lists, never raising",
          bad.get("ok") is False and bad.get("ahead") == []
          and bad.get("unmerged_branches") == [], bad)
finally:
    shutil.rmtree(_TMP, ignore_errors=True)

print("\n---\ne6f99138acd1: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
