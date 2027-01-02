#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the tag LIFECYCLE and the worktree LOCK/UNLOCK, in UI + CLI + TOOLS.) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""11cd8f600b23 — the tag LIFECYCLE and the worktree LOCK/UNLOCK, in UI + CLI + TOOLS.

Operator (2026-12-07): *"tutti i comandi dai branch e worktree per fare cose … e chissa
che altre cose … e scarna la UI del source control rispetto a cio che si puo fare"*,
plus the review/tag parity requests. GitLens' Tags view creates/pushes/deletes tags and
its worktree node locks/unlocks a tree; the panel only listed tags read-only and only
forked/removed worktrees. This pins the SAME backend the panel and the agent tool drive
(`core/repogit.py`), so a tag can be made/pushed/deleted and a worktree locked/unlocked
from the UI, the CLI (`forge.py git …`) and the `git.*` tools — ONE implementation.

Deterministic: a throwaway git repo (+ a local bare remote) under a temp dir, no server,
no model, no network.
Run: python3 tests/acceptance/11cd8f600b23_scm_tag_worktree_lock_lifecycle.py
"""
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1708-")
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


# ---- 0. a real throwaway repo, a bare remote, one commit ----------------------
REPO_T = os.path.join(TMP, "repo")
os.makedirs(REPO_T)
git(REPO_T, "init", "-q", "-b", "main")
git(REPO_T, "config", "user.email", "t@example.com")
git(REPO_T, "config", "user.name", "t")
git(REPO_T, "config", "commit.gpgsign", "false")
open(os.path.join(REPO_T, "a.txt"), "w").write("one\n")
git(REPO_T, "add", "a.txt")
git(REPO_T, "commit", "-q", "-m", "first")
REMOTE = os.path.join(TMP, "remote.git")
git(TMP, "init", "-q", "--bare", REMOTE)
git(REPO_T, "remote", "add", "origin", REMOTE)
check("the temp repo has a HEAD on main",
      git(REPO_T, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == "main", "")

# ---- 1. tag_create (lightweight + annotated) ----------------------------------
r = repogit.tag_create(REPO_T, "v1.0")
check("tag_create makes a lightweight tag at HEAD",
      r.get("ok") and r.get("tag") == "v1.0" and r.get("annotated") is False
      and git(REPO_T, "rev-parse", "--verify", "refs/tags/v1.0").returncode == 0, r)
r = repogit.tag_create(REPO_T, "v2.0", message="the release note")
check("tag_create with a message makes an ANNOTATED tag",
      r.get("ok") and r.get("annotated") is True
      and git(REPO_T, "cat-file", "-t", "refs/tags/v2.0").stdout.strip() == "tag", r)
check("tag_create refuses an invalid name",
      repogit.tag_create(REPO_T, "bad name..x").get("ok") is False)
check("tag_create refuses a ref that is not a commit",
      repogit.tag_create(REPO_T, "v3.0", ref="nope").get("ok") is False)
# an existing tag: refused with `exists`, then moved with force
r = repogit.tag_create(REPO_T, "v1.0")
check("tag_create on an existing tag flags `exists` instead of retargeting",
      r.get("ok") is False and r.get("exists") is True, r)
git(REPO_T, "tag", "v1.0-old")
r = repogit.tag_create(REPO_T, "v1.0", force=True)
check("tag_create force moves the existing tag", r.get("ok") and r.get("forced") is True, r)

# ---- 2. tags listing carries the new tag --------------------------------------
r = repogit.tags(REPO_T)
names = {t.get("name") for t in (r.get("tags") or [])}
check("tags() lists the created tags", "v1.0" in names and "v2.0" in names, names)

# ---- 3. tag_push (one tag, then all) ------------------------------------------
r = repogit.tag_push(REPO_T, "v1.0")
check("tag_push sends ONE tag to the remote",
      r.get("ok") and git(REMOTE, "rev-parse", "--verify", "refs/tags/v1.0").returncode == 0, r)
r = repogit.tag_push(REPO_T)
check("tag_push with no name sends every tag",
      r.get("ok") and git(REMOTE, "rev-parse", "--verify", "refs/tags/v2.0").returncode == 0, r)
check("tag_push refuses an invalid name",
      repogit.tag_push(REPO_T, "bad name").get("ok") is False)

# ---- 4. tag_delete (local only) -----------------------------------------------
r = repogit.tag_delete(REPO_T, "v2.0")
check("tag_delete removes the LOCAL tag",
      r.get("ok") and git(REPO_T, "rev-parse", "--verify", "refs/tags/v2.0").returncode != 0, r)
check("tag_delete leaves the pushed REMOTE tag alone (delete is local)",
      git(REMOTE, "rev-parse", "--verify", "refs/tags/v2.0").returncode == 0)
check("tag_delete refuses a missing tag",
      repogit.tag_delete(REPO_T, "ghost").get("ok") is False)

# ---- 5. worktree lock / unlock ------------------------------------------------
r = repogit.worktree_add(REPO_T, "wt-lock")
WT = r.get("worktree")
check("worktree_add creates a linked worktree", r.get("ok") and os.path.isdir(WT or ""), r)
check("worktree_lock refuses the main checkout",
      repogit.worktree_lock(REPO_T, REPO_T).get("ok") is False)
check("worktree_lock refuses a path that is not a worktree",
      repogit.worktree_lock(REPO_T, os.path.join(TMP, "nope")).get("ok") is False)
r = repogit.worktree_lock(REPO_T, WT, reason="driving it")
check("worktree_lock locks a linked worktree and keeps the reason",
      r.get("ok") and r.get("locked") is True
      and git(REPO_T, "worktree", "list", "--porcelain").stdout.find("locked") >= 0, r)
# `repos()` must report the lock so the panel can draw the badge + offer Unlock
rr = repogit.repos(REPO_T)
row = next((x for x in (rr.get("repos") or []) if x.get("path") == os.path.realpath(WT)), {})
check("repos() carries `locked` on the worktree row",
      row.get("worktree") is True and row.get("locked") is True, row)
# a LOCKED worktree cannot be removed: the answer says `locked`, no data is lost
r = repogit.worktree_remove(REPO_T, WT)
check("worktree_remove refuses a LOCKED worktree and flags `locked`",
      r.get("ok") is False and r.get("locked") is True and os.path.isdir(WT), r)
r = repogit.worktree_unlock(REPO_T, WT)
check("worktree_unlock unlocks it", r.get("ok") and r.get("locked") is False, r)
rr = repogit.repos(REPO_T)
row = next((x for x in (rr.get("repos") or []) if x.get("path") == os.path.realpath(WT)), {})
check("repos() reports the worktree as unlocked again", row.get("locked") is False, row)
r = repogit.worktree_remove(REPO_T, WT)
check("after unlock the worktree removes cleanly",
      r.get("ok") and not os.path.isdir(WT), r)

# ---- 6. the TOOLS: git.<verb> with effect + required + gate -------------------
from longrun.tools import registry as REG  # noqa: E402

WANT = {
    "tag_create": ("write", ["name"]),
    "tag_delete": ("delete", ["name"]),
    "tag_push": ("external", []),
    "worktree_lock": ("write", ["path"]),
    "worktree_unlock": ("write", ["path"]),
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
check("the tag/lock reads stay ungated where they are reads",
      not REG.subtool_gate("git.tags", {}))

# ---- 7. the API + the UI + the CLI are wired ---------------------------------
_api = open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"), encoding="utf-8").read()
check("api: /api/git/tag is served by git_tag(body)",
      '"/api/git/tag"' in _api and "def git_tag(body)" in _api)
check("api: git_tag carries create / delete / push",
      'act == "delete"' in _api and 'act == "push"' in _api)
check("api: /api/git/worktree carries lock / unlock",
      'act in ("lock", "unlock")' in _api
      and "worktree_lock" in _api and "worktree_unlock" in _api)

_ui = open(os.path.join(REPO, "webui", "assets", "app", "20-git.js"), encoding="utf-8").read()
check("ui: the Tags section is a control surface (create / push / delete)",
      "data-git-tag-new" in _ui and "data-git-tag-push" in _ui and "data-git-tag-del" in _ui
      and "async function gitCreateTag(" in _ui and "async function gitDeleteTag(" in _ui
      and "async function gitPushTags(" in _ui)
check("ui: the worktree menu offers lock / unlock",
      "Lock this worktree" in _ui and "Unlock this worktree" in _ui
      and "async function gitLockWorktree(" in _ui and "async function gitUnlockWorktree(" in _ui)
check("ui: a locked worktree carries the lock state + a drawn badge",
      "data-git-worktree-locked" in _ui and "gitrepo-lock" in _ui
      and '_gitIcon("lock")' in _ui)
check("ui: every tag/lock door is wired",
      'wire("[data-git-tag-new]"' in _ui and 'wire("[data-git-tag-del]"' in _ui
      and 'wire("[data-git-tag-push]"' in _ui and 'wire("[data-git-tag-pushall]"' in _ui)

_css = open(os.path.join(REPO, "webui", "assets", "app.css"), encoding="utf-8").read()
check("css: the tag bar / actions and the lock badge are styled",
      ".git-tags-bar" in _css and ".git-tag-acts" in _css and ".gitrepo-lock" in _css)

_forge = open(os.path.join(REPO, "src", "longrun", "core", "forge.py"), encoding="utf-8").read()
check("cli: the git action list carries the tag/lock verbs",
      all(('"%s"' % a) in _forge for a in
          ("tag-create", "tag-delete", "tag-push", "worktree-lock", "worktree-unlock")))
check("cli: the tag route is declared in ROUTES",
      '"api_git_tag"' in _forge and '"/api/git/tag"' in _forge)
check("cli: `git tag-push` maps to api_git_tag in _GIT_WRITE",
      '"tag-push": "api_git_tag"' in _forge)

cli_doc = open(os.path.join(REPO, "docs", "CLI.md"), encoding="utf-8").read()
check("docs: CLI.md lists the tag/lock verbs and the route",
      "git tag-create" in cli_doc and "git worktree-lock" in cli_doc
      and "| POST | `/api/git/tag` |" in cli_doc)

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
