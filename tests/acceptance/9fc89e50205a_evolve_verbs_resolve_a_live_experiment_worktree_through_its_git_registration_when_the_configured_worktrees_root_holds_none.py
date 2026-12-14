#!/usr/bin/env python3
"""9fc89e50205a — evolve verbs resolve a LIVE experiment through its git registration.

Pins the defect measured live on 2026-12-14 (run_8097861e): `evolve.status` reported
an experiment `live: true` at the path GIT registers (`git worktree list --porcelain`),
while `evolve.commit` refused twice with "unknown experiment (no worktree)" because
`_worktree_path` (src/longrun/core/evolution.py:437) joins ONLY the configured
`worktrees_root` — and the worktree had been created under a different effective root
(the SELF default vs the active target's DATA_DIR/evo-worktrees/<slug>). Two sources
of truth disagreed; the refusal sites :864 (commit), :1442 (rebase), :1491 (continue),
:1528 (abort) all share the same blind lookup.

The pinned contract: the git REGISTRATION is where an experiment LIVES. When the
configured `<worktrees_root>/evo-<name>` does not exist but git registers a worktree
for branch `evo/<name>`, the write verbs operate on the registered path. When NEITHER
exists, the refusal stays (a registration-less branch must never conjure a worktree).

A throwaway git repository is used (`LONGRUN_EVO_REPO` + `LONGRUN_EVO_ROOT`), so the
checkout is never touched. No model, no network, no server.

Run: python3 tests/acceptance/9fc89e50205a_evolve_verbs_resolve_a_live_experiment_worktree_through_its_git_registration_when_the_configured_worktrees_root_holds_none.py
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

    root_a = os.path.join(d, "wt-a")          # where the experiment is CREATED
    root_b = os.path.join(d, "wt-b")          # an EMPTY root the env is re-pointed to
    os.makedirs(root_b)

    os.environ["LONGRUN_EVO_REPO"] = repo
    os.environ["LONGRUN_EVO_ROOT"] = root_a
    os.environ["LONGRUN_EVO_BASE"] = "Experimental-Refactor"
    os.environ["LONGRUN_EVO_MERGE"] = "Experimental-Refactor"
    os.environ["LONGRUN_EVO_ENABLED"] = "1"

    from longrun.core import evolution as ev  # noqa: E402
    from longrun.tools import tools  # noqa: E402

    def call(**kw):
        kw.setdefault("action", "status")
        kw.setdefault("self", True)          # this test pins the SELF target
        return tools._evolve(kw, "9fc89e50205a")

    try:
        # ── A · the experiment is created under root A ────────────────────────
        c = call(action="create", name="probe")
        check("A1 create makes the worktree under the configured root",
              c.get("ok") and c.get("path", "").startswith(root_a), c)

        # ── B · the effective root moves; git still registers the worktree ────
        os.environ["LONGRUN_EVO_ROOT"] = root_b   # simulates the target/SELF split
        lst = call(action="list")
        row = next((e for e in lst.get("experiments", []) if e["name"] == "probe"), {})
        check("B1 status/list still reports the experiment live at the REGISTERED path",
              row.get("live") is True and row.get("path", "").startswith(root_a), row)
        check("B2 the configured path under the NEW root does not exist",
              not os.path.isdir(os.path.join(root_b, "evo-probe")))

        # ── C · commit must operate on the registered worktree (the defect) ───
        wt = row.get("path", "")
        with open(os.path.join(wt, "src", "longrun", "m.py"), "w") as f:
            f.write("v=2\n")
        cm = call(action="commit", name="probe", summary="bump m.py to v=2",
                  changes=["src/longrun/m.py: v=1 -> v=2"],
                  why="the registration, not the configured root, locates a live experiment")
        check("C1 commit resolves the live worktree through its git registration",
              cm.get("ok") is True and str(cm.get("subject", "")).startswith("evo(probe):"),
              cm.get("error") or cm)
        b_sha = _git(repo, "rev-parse", "evo/probe").stdout.strip()
        t_sha = _git(repo, "rev-parse", "evo/base-probe").stdout.strip()
        check("C2 the commit landed on the experiment branch (tip != base)",
              _git(repo, "rev-parse", "--verify", "refs/heads/evo/probe").returncode == 0
              and bool(b_sha) and b_sha != t_sha, "%s vs %s" % (b_sha, t_sha))

        # ── D · no registration anywhere => the refusal STAYS ─────────────────
        rm = _git(repo, "worktree", "remove", "--force", wt)
        check("D1 setup: the worktree is gone and deregistered",
              rm.returncode == 0 and not os.path.isdir(wt)
              and not ev._worktree_map().get("evo/probe"), rm.stderr)
        ghost = call(action="commit", name="probe", summary="must refuse",
                     changes=["nothing"], why="no worktree exists anywhere")
        check("D2 a branch with NO registered worktree and NO configured dir still refuses",
              ghost.get("ok") is False and "no worktree" in ghost.get("error", ""), ghost)
    finally:
        for k in ("LONGRUN_EVO_REPO", "LONGRUN_EVO_ROOT", "LONGRUN_EVO_BASE",
                  "LONGRUN_EVO_MERGE", "LONGRUN_EVO_ENABLED"):
            os.environ.pop(k, None)

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
