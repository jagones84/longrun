#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the branch/worktree LIFECYCLE: create, rename, delete, fork, remove, prune.) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""a69e3d8257f4 — the branch/worktree LIFECYCLE: create, rename, delete, fork, remove, prune.

Operator (2026-12-07): *"tutti i comandi dai branch e worktree per fare cose, eliminarli,
fare fork, fare chissa che altre cose … e scarna la UI del source control rispetto a cio
che si puo fare"*. GitLens/TRAE expose the whole lifecycle; the panel only offered switch +
create. This pins the SAME backend the panel and the agent tool drive (`core/repogit.py`),
so a branch or a worktree can be made, renamed, forked, removed and pruned from the UI, the
CLI (`forge.py git …`) and the `git.*` tools — ONE implementation, never a second.

Deterministic: a throwaway git repo under a temp dir, no server, no model, no network.
Run: python3 tests/acceptance/a69e3d8257f4_scm_branch_worktree_lifecycle.py
"""
import os
import re
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1706-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_GIT_WORKTREES_ROOT"] = os.path.join(TMP, "wts")
os.makedirs(os.environ["LONGRUN_CONFIG_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import repogit  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)[:300]) if detail else ""))


def git(cwd, *args):
    return subprocess.run(["git"] + list(args), cwd=cwd, capture_output=True, text=True)


# ---- 0. a real throwaway repo with one commit --------------------------------
REPO_T = os.path.join(TMP, "repo")
os.makedirs(REPO_T)
git(REPO_T, "init", "-q")
git(REPO_T, "config", "user.email", "t@example.com")
git(REPO_T, "config", "user.name", "t")
git(REPO_T, "config", "commit.gpgsign", "false")
open(os.path.join(REPO_T, "a.txt"), "w").write("one\n")
git(REPO_T, "add", "a.txt")
git(REPO_T, "commit", "-q", "-m", "first")
check("the temp repo has a HEAD", git(REPO_T, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() in ("master", "main"))

# ---- 1. branch_create --------------------------------------------------------
r = repogit.branch_create(REPO_T, "feature/x")
check("branch_create makes a branch without checking it out",
      r.get("ok") and r.get("branch") == "feature/x"
      and git(REPO_T, "rev-parse", "--verify", "refs/heads/feature/x").returncode == 0
      and git(REPO_T, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() != "feature/x", r)
check("branch_create reuses a name that already exists (idempotent, 2026-12-29)",
      (lambda r: r.get("ok") and r.get("reused") is True)(repogit.branch_create(REPO_T, "feature/x")))
check("branch_create refuses an invalid name",
      repogit.branch_create(REPO_T, "bad name..x").get("ok") is False)
r = repogit.branch_create(REPO_T, "feature/from-base", base="feature/x")
check("branch_create honours an explicit base",
      r.get("ok") and git(REPO_T, "rev-parse", "--verify", "refs/heads/feature/from-base").returncode == 0, r)

# ---- 2. branch_rename --------------------------------------------------------
r = repogit.branch_rename(REPO_T, "feature/from-base", "feature/renamed")
check("branch_rename renames the ref",
      r.get("ok") and r.get("to") == "feature/renamed"
      and git(REPO_T, "rev-parse", "--verify", "refs/heads/feature/renamed").returncode == 0
      and git(REPO_T, "rev-parse", "--verify", "refs/heads/feature/from-base").returncode != 0, r)
check("branch_rename refuses an existing target",
      repogit.branch_rename(REPO_T, "feature/renamed", "feature/x").get("ok") is False)
check("branch_rename refuses a missing source",
      repogit.branch_rename(REPO_T, "nope", "whatever").get("ok") is False)

# ---- 3. branch_delete --------------------------------------------------------
cur = git(REPO_T, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
check("branch_delete refuses the branch checked out here",
      repogit.branch_delete(REPO_T, cur).get("ok") is False)
check("branch_delete refuses a missing branch",
      repogit.branch_delete(REPO_T, "ghost").get("ok") is False)
# a fully-merged branch deletes with the safe -d
git(REPO_T, "branch", "merged-b")
r = repogit.branch_delete(REPO_T, "merged-b")
check("branch_delete deletes a merged branch",
      r.get("ok") and git(REPO_T, "rev-parse", "--verify", "refs/heads/merged-b").returncode != 0, r)
# an UNMERGED branch: -d refuses, the answer says `unmerged`, `force` drops it
git(REPO_T, "checkout", "-q", "-b", "unmerged-b")
open(os.path.join(REPO_T, "b.txt"), "w").write("x\n")
git(REPO_T, "add", "b.txt")
git(REPO_T, "commit", "-q", "-m", "only here")
git(REPO_T, "checkout", "-q", cur)
r = repogit.branch_delete(REPO_T, "unmerged-b")
check("branch_delete flags an unmerged branch instead of dropping it",
      r.get("ok") is False and r.get("unmerged") is True, r)
r = repogit.branch_delete(REPO_T, "unmerged-b", force=True)
check("branch_delete force drops the unmerged branch",
      r.get("ok") and git(REPO_T, "rev-parse", "--verify", "refs/heads/unmerged-b").returncode != 0, r)

# ---- 4. worktree_add / worktree_remove / prune -------------------------------
r = repogit.worktree_add(REPO_T, "wt-one")
check("worktree_add creates a linked worktree on a new branch",
      r.get("ok") and r.get("created") is True and os.path.isdir(r.get("worktree") or ""), r)
WT = r.get("worktree")
held = repogit.branch_worktrees(REPO_T)
check("the worktree's branch is reported as held", held.get("wt-one") == os.path.realpath(WT), held)
check("branch_delete refuses a branch a worktree holds",
      (lambda d: d.get("ok") is False and d.get("code") == "worktree")(repogit.branch_delete(REPO_T, "wt-one")))
check("worktree_remove refuses the main checkout",
      repogit.worktree_remove(REPO_T, REPO_T).get("ok") is False)
check("worktree_remove refuses a path that is not a worktree",
      repogit.worktree_remove(REPO_T, os.path.join(TMP, "nope")).get("ok") is False)
# a dirty worktree: refused, flagged `dirty`, then removed with force
open(os.path.join(WT, "dirty.txt"), "w").write("uncommitted\n")
r = repogit.worktree_remove(REPO_T, WT)
check("worktree_remove flags a dirty tree instead of losing the work",
      r.get("ok") is False and r.get("dirty") is True, r)
r = repogit.worktree_remove(REPO_T, WT, force=True)
check("worktree_remove force removes the dirty worktree",
      r.get("ok") and not os.path.isdir(WT), r)
# prune: a worktree folder deleted by hand leaves a stale record
r = repogit.worktree_add(REPO_T, "wt-stale")
STALE = r.get("worktree")
import shutil  # noqa: E402
shutil.rmtree(STALE, ignore_errors=True)
r = repogit.worktree_prune(REPO_T)
check("worktree_prune drops the record of a folder that is gone",
      r.get("ok") and len(r.get("pruned") or []) >= 1, r)

# ---- 5. fork -----------------------------------------------------------------
r = repogit.fork(REPO_T, base=cur, branch="fork/mine")
check("fork opens a new branch off a point in a new worktree",
      r.get("ok") and r.get("branch") == "fork/mine"
      and git(REPO_T, "rev-parse", "--verify", "refs/heads/fork/mine").returncode == 0
      and os.path.isdir(r.get("worktree") or ""), r)
r2 = repogit.fork(REPO_T)
check("fork derives the branch/folder when not given",
      r2.get("ok") and str(r2.get("branch") or "").startswith("fork/"), r2)

# ---- 6. the TOOLS: the git.<verb> lifecycle with effect + gate ----------------
from longrun.tools import registry as REG  # noqa: E402

WANT = {
    "branch_create": ("write", ["name"]),
    "branch_delete": ("delete", ["name"]),
    "branch_rename": ("write", ["name", "new_name"]),
    "branch_switch": ("write", ["name"]),
    "worktree_add": ("write", ["name"]),
    "worktree_remove": ("delete", ["path"]),
    "worktree_prune": ("write", []),
    "fork": ("write", []),
}
for verb, (eff, req) in WANT.items():
    name = "git." + verb
    spec = REG.tool_spec(name) or {}
    sch = spec.get("schema") or {}
    row = REG.effect_row(name) or {}
    gate = REG.subtool_gate(name, {})
    check("tool %s: effect=%s, required=%s, gated" % (name, eff, req),
          row.get("effect") == eff and list(sch.get("required") or []) == req and bool(gate),
          (row.get("effect"), sch.get("required"), bool(gate)))
# the reads stay UNGATED (a read must not need approval)
check("the git READS stay ungated",
      not REG.subtool_gate("git.branches", {}) and not REG.subtool_gate("git.worktrees", {})
      and not REG.subtool_gate("git.review", {}))

# ---- 7. the API + the UI + the CLI are wired --------------------------------
_api = open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"), encoding="utf-8").read()
check("api: the branch/worktree/fork routes are declared",
      '"/api/git/branch"' in _api and '"/api/git/fork"' in _api
      and "def git_branch(body)" in _api and "def git_fork(body)" in _api)
check("api: /api/git/worktree carries the lifecycle actions",
      'act == "remove"' in _api and 'act == "prune"' in _api)
# ONE door serves the panel (`branch`) AND the CLI/tool (`name`) — the create-worktree
# contract predates the tool verb, so a caller naming the branch `name` must not fail.
check("api: worktree-add accepts the panel's `branch` and the CLI/tool `name`",
      'b.get("branch") or b.get("name")' in _api)

_ui = open(os.path.join(REPO, "webui", "assets", "app", "20-git.js"), encoding="utf-8").read()
check("ui: the branch menu offers rename / delete / fork",
      "Rename the current branch" in _ui and "Delete a branch" in _ui
      and "Fork this branch into a worktree" in _ui
      and "async function gitRenameBranch(" in _ui and "async function gitDeleteBranch(" in _ui
      and "async function gitForkBranch(" in _ui)
check("ui: a linked worktree row carries the lifecycle menu",
      "data-git-worktree-menu" in _ui and "function _gitWorktreeMenuHtml(" in _ui
      and "async function gitRemoveWorktree(" in _ui and "async function gitPruneWorktrees(" in _ui)
check("ui: 'Prune stale worktrees' is on the repository menu",
      "Prune stale worktrees" in _ui)
check("ui: every lifecycle door is wired",
      'wire("[data-git-worktree-menu]"' in _ui)

_forge = open(os.path.join(REPO, "src", "longrun", "core", "forge.py"), encoding="utf-8").read()
check("cli: the git action list carries the lifecycle verbs",
      all(('"%s"' % a) in _forge for a in
          ("branch-create", "branch-delete", "branch-rename", "worktree-add",
           "worktree-remove", "worktree-prune", "fork")))
check("cli: the new routes are declared in ROUTES",
      '"api_git_branch"' in _forge and '"api_git_fork"' in _forge and '"api_git_worktree"' in _forge)
check("cli: `worktrees` is documented in the usage block",
      "forge.py worktrees" in (__import__("longrun.core.forge", fromlist=["x"]).__doc__ or ""))

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
