#!/usr/bin/env python3
"""b207f883bcf4 — A foreign (non-evo) branch merges by full name under the same gates

WHY: operator order 2026-12-15 — `evolution.merge` refused any branch whose
tip was not `evo(<name>): …`, forcing agents to re-copy worktrees instead of
merging them (the `auto/scheduled-2026-12-15-harness-update` incident). The
prefix is the evolve-commit contract, not git's law: a foreign branch must
merge under the SAME gates (dirty trunk, dry-run, loss-risk, restore tag,
test oracle), passed by full name.

A throwaway git repository is used (`LONGRUN_EVO_REPO` + `LONGRUN_EVO_ROOT`), so
the checkout is never touched. No model, no network, no server.

Run: python3 tests/acceptance/b207f883bcf4_a_foreign_non_evo_branch_merges_by_full_name_under_the_same_gates.py
"""
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def _git(root, *argv):
    return subprocess.run(["git", "-C", root] + list(argv),
                          capture_output=True, text=True)


with tempfile.TemporaryDirectory() as d:
    repo = os.path.join(d, "repo")
    os.makedirs(os.path.join(repo, "src", "longrun"))
    os.makedirs(os.path.join(repo, "webui"))
    os.makedirs(os.path.join(repo, "tests", "acceptance"))
    _git(repo, "init", "-q", "-b", "Experimental-Refactor")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    with open(os.path.join(repo, "src", "longrun", "m.py"), "w") as f:
        f.write("v=1\n")
    with open(os.path.join(repo, "tests", "acceptance", "t.py"), "w") as f:
        f.write("x=1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    _git(repo, "branch", "master")

    os.environ["LONGRUN_EVO_REPO"] = repo
    os.environ["LONGRUN_EVO_ROOT"] = os.path.join(d, "wt")
    os.environ["LONGRUN_EVO_BASE"] = "Experimental-Refactor"
    os.environ["LONGRUN_EVO_MERGE"] = "Experimental-Refactor"
    os.environ["LONGRUN_EVO_ENABLED"] = "1"

    from longrun.tools import tools  # noqa: E402

    def call(**kw):
        kw.setdefault("action", "status")
        kw.setdefault("self", True)          # this test pins the SELF target
        return tools._evolve(kw, "b207f883bcf4")

    # A foreign fix branch in a linked worktree, tip NOT an evolve commit.
    foreign = _git(repo, "worktree", "add", "-q", "-b", "fix/x",
                   os.path.join(d, "foreign"), "Experimental-Refactor")
    check("F0 the foreign worktree exists", foreign.returncode == 0,
          foreign.stderr)
    with open(os.path.join(d, "foreign", "tests", "acceptance", "x.py"), "w") as f:
        f.write("y=1\n")
    _git(os.path.join(d, "foreign"), "add", "-A")
    _git(os.path.join(d, "foreign"), "commit", "-qm", "hand-written foreign tip")

    r = call(action="merge", name="fix/x")
    check("F1 a foreign branch merges by full name", bool(r.get("ok")), r.get("error"))
    check("F2 a restore tag was torn", bool(r.get("restore")), r)
    head_txt = _git(repo, "show", "HEAD:tests/acceptance/x.py").stdout
    check("F3 the merged tree carries the foreign change", "y=1" in head_txt, head_txt)

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
