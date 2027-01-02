#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (GitLens' COMMIT actions: tag / branch / fork a single commit.) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""be3ff15206f2 — GitLens' COMMIT actions: tag / branch / fork a single commit.

Operator (2026-12-07): *"tutti i comandi dai branch e worktree per fare cose … e chissa
che altre cose … e scarna la UI del source control rispetto a cio che si puo fare"*.
GitLens' commit row context menu creates a tag at a commit, creates a branch at a commit
and (our extension) forks a commit into a worktree. The panel's commit right-click menu
only offered the SELECTION verbs (review / copy / clear); this adds the three per-commit
actions, each REUSING an existing backend (`/api/git/tag`, `/api/git/branch`,
`/api/git/fork`) — never a second path.

Deterministic: a throwaway git repo under a temp dir for the backend claim, plus STATIC
pins on the WebUI source. No server, no model, no network.
Run: python3 tests/acceptance/be3ff15206f2_scm_commit_actions.py
"""
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1709-")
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


# ---- the backend the menu calls: a branch/tag AT a specific commit -------------
REPO_T = os.path.join(TMP, "repo")
os.makedirs(REPO_T)
git(REPO_T, "init", "-q", "-b", "main")
git(REPO_T, "config", "user.email", "t@example.com")
git(REPO_T, "config", "user.name", "t")
git(REPO_T, "config", "commit.gpgsign", "false")
open(os.path.join(REPO_T, "a.txt"), "w").write("one\n")
git(REPO_T, "add", "a.txt")
git(REPO_T, "commit", "-q", "-m", "first")
FIRST = git(REPO_T, "rev-parse", "HEAD").stdout.strip()
open(os.path.join(REPO_T, "b.txt"), "w").write("two\n")
git(REPO_T, "add", "b.txt")
git(REPO_T, "commit", "-q", "-m", "second")

# "Create a branch at <sha>" -> branch_create(base=sha); the branch points AT that sha
r = repogit.branch_create(REPO_T, "feature/at-first", base=FIRST)
check("branch_create(base=<sha>) points a new branch AT that commit",
      r.get("ok")
      and git(REPO_T, "rev-parse", "feature/at-first").stdout.strip() == FIRST
      and git(REPO_T, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == "main", r)
# "Create a tag at <sha>" -> tag_create(ref=sha)
r = repogit.tag_create(REPO_T, "v-at-first", ref=FIRST)
check("tag_create(ref=<sha>) tags that commit, not HEAD",
      r.get("ok")
      and git(REPO_T, "rev-list", "-n", "1", "v-at-first").stdout.strip() == FIRST, r)

# ---- the UI wiring (static) ----------------------------------------------------
_ui = open(os.path.join(REPO, "webui", "assets", "app", "20-git.js"), encoding="utf-8").read()
check("ui: the commit menu offers create-tag / create-branch / fork",
      '"Create a tag at " + short' in _ui
      and '"Create a branch at " + short' in _ui
      and '"Fork from " + short' in _ui)
check("ui: those items call the EXISTING backends (tag / branch / fork)",
      "act: () => gitCreateTag(repo, sha)" in _ui
      and "act: () => gitCreateBranchAt(repo, sha)" in _ui
      and "act: () => gitForkBranch(repo, sha)" in _ui)
check("ui: gitCreateBranchAt writes a ref WITHOUT switching (action:create, base:sha)",
      "async function gitCreateBranchAt(" in _ui
      and '{ action: "create", name: n, base: sha }' in _ui)

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
