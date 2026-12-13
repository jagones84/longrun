#!/usr/bin/env python3
"""52ce69a085c8 — guard doors trunk

WHY: six CONFIRMED guard holes (integrator probed the guard functions, no real
refs touched): shell-door let ref-minting verbs through on the shared checkout
(branch/tag/notes/worktree), the tool-door let non-force branch_delete and
worktree_remove through on trunk, push matched only refspec text (--all/HEAD
sailed through), tag_create+force was allowed from a linked worktree (shared
evo/base-* tags movable by hand), read-only `stash list/show` was BLOCKED,
and restore_trunk lacked the serialising lock every sibling mutating verb
carries. All six are pinned here against the guard functions directly.

Run: python3 tests/acceptance/52ce69a085c8_guard_doors_trunk.py
"""
import ast
import contextlib
import io
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "scripts", "hooks"))
sys.path.insert(0, os.path.join(REPO, "src"))
import guard_git
import longrun.core.repogit as repogit

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


MAIN = "/trunk checkout-main"
WT = "/trunk checkout-wt1"
LINKED = {MAIN, WT}


def decide(target, sub, seg):
    with contextlib.redirect_stdout(io.StringIO()):
        return guard_git._decide_op(target, sub, seg, MAIN, LINKED)


def tool(args, verb="run"):
    with contextlib.redirect_stdout(io.StringIO()):
        return guard_git._guard_git(args, "git." + verb if "." not in verb else verb,
                                    MAIN, LINKED, MAIN)


BLOCK, ALLOW = 2, 0

# ---- C-001: shell-door ref-minting verbs BLOCKED on the shared checkout ----
for name, seg, sub in [
        ("branch -d", "git branch -d evo/x", "branch"),
        ("branch -D", "git branch -D evo/x", "branch"),
        ("branch create", "git branch evo/newthing", "branch"),
        ("branch -m rename", "git branch -m old new", "branch"),
        ("tag create", "git tag v9.9.9", "tag"),
        ("tag -f move", "git tag -f v9.9.9", "tag"),
        ("tag -d", "git tag -d v9.9.9", "tag"),
        ("notes add", "git notes add -m note HEAD", "notes"),
        ("worktree remove", "git worktree remove /tmp/wt-gone", "worktree"),
        ("worktree add", "git worktree add /tmp/wt-new -b evo/new", "worktree"),
]:
    check("C-001 shell `%s` on trunk is BLOCKED" % name,
          decide(MAIN, sub, seg) == BLOCK, (decide(MAIN, sub, seg), seg))

# ---- C-001: pure reads still ALLOW, linked worktree writes ALLOW ----
for name, seg, sub in [
        ("branch list", "git branch", "branch"),
        ("branch -a", "git branch -a", "branch"),
        ("tag list", "git tag", "tag"),
        ("tag -l", "git tag -l 'v*'", "tag"),
        ("notes list", "git notes list", "notes"),
        ("worktree list", "git worktree list --porcelain", "worktree"),
]:
    check("C-001 read `%s` on trunk stays ALLOWED" % name,
          decide(MAIN, sub, seg) == ALLOW, (decide(MAIN, sub, seg), seg))
for name, seg, sub in [
        ("branch create", "git branch evo/newthing", "branch"),
        ("tag create", "git tag v9.9.9", "tag"),
        ("notes add", "git notes add -m note HEAD", "notes"),
]:
    check("C-001 `%s` inside a linked worktree stays ALLOWED" % name,
          decide(WT, sub, seg) == ALLOW, (decide(WT, sub, seg), seg))

# ---- C-002: tool-door branch_delete / worktree_remove BLOCKED on trunk ----
for verb, args in [
        ("branch_delete", {"action": "branch_delete", "name": "evo/x"}),
        ("branch_delete -f", {"action": "branch_delete", "name": "evo/x", "force": True}),
        ("worktree_remove", {"action": "worktree_remove", "name": "x"}),
        ("worktree_remove -f", {"action": "worktree_remove", "name": "x", "force": True}),
]:
    check("C-002 git.%s on trunk is BLOCKED" % verb,
          tool(args) == BLOCK, (tool(args), verb))
check("C-002 git.branch_delete inside a linked worktree stays ALLOWED",
      tool({"action": "branch_delete", "name": "evo/x", "repo": WT}) == ALLOW)

# ---- C-004: push --all / HEAD BLOCKED, safe pushes stay ALLOWED ----
for name, seg in [
        ("push origin main", "git push origin main"),
        ("push origin --all", "git push origin --all"),
        ("push --mirror", "git push origin --mirror"),
        ("push origin HEAD", "git push origin HEAD"),
        ("push HEAD:main", "git push origin HEAD:main"),
]:
    check("C-004 `%s` is BLOCKED" % name,
          decide(MAIN, "push", seg) == BLOCK, (decide(MAIN, "push", seg), seg))
check("C-004 `push origin evo/x` stays ALLOWED",
      decide(WT, "push", "git push origin evo/x") == ALLOW)

# ---- C-003: read-only stash ALLOWED, mutating stash BLOCKED on trunk ----
for name, seg in [("stash list", "git stash list"),
                  ("stash show", "git stash show"),
                  ("stash show -p", "git stash show -p stash@{0}")]:
    check("C-003 read `%s` on trunk stays ALLOWED" % name,
          decide(MAIN, "stash", seg) == ALLOW, (decide(MAIN, "stash", seg), seg))
for name, seg in [("bare stash", "git stash"),
                  ("stash push", "git stash push -m wip"),
                  ("stash pop", "git stash pop"),
                  ("stash drop", "git stash drop")]:
    check("C-003 mutating `%s` on trunk is BLOCKED" % name,
          decide(MAIN, "stash", seg) == BLOCK, (decide(MAIN, "stash", seg), seg))

# ---- C-006: tag_create+force refused even from a linked worktree ----
check("C-006 tool git.tag_create+force from a linked worktree is BLOCKED",
      tool({"action": "tag_create", "name": "evo/base-x", "force": True,
            "repo": WT}) == BLOCK)
check("C-006 tool git.tag_create without force in a linked worktree stays ALLOWED",
      tool({"action": "tag_create", "name": "wt-local-tag", "repo": WT}) == ALLOW)

# ---- C-006b: repogit.tag_create refuses force on shared evo/* tags ----
_tmp = tempfile.mkdtemp(prefix="guard-doors-repogit-")
try:
    subprocess.run(["git", "init", "-q", "-b", "main", _tmp], check=True)
    subprocess.run(["git", "-C", _tmp, "config", "user.email", "t@t"], check=True)
    subprocess.run(["git", "-C", _tmp, "config", "user.name", "t"], check=True)
    with open(os.path.join(_tmp, "f.txt"), "w") as f:
        f.write("base\n")
    subprocess.run(["git", "-C", _tmp, "add", "f.txt"], check=True)
    subprocess.run(["git", "-C", _tmp, "commit", "-qm", "base"], check=True)
    r = repogit.tag_create(_tmp, "evo/base-probe", force=True)
    check("C-006 repogit.tag_create force on evo/* is REFUSED",
          r.get("ok") is False, r)
    rc = subprocess.run(["git", "-C", _tmp, "tag", "--list", "evo/base-probe"],
                        capture_output=True, text=True)
    check("C-006 refused force created no tag", rc.stdout.strip() == "", rc.stdout)
    r2 = repogit.tag_create(_tmp, "wt-local-tag")
    check("C-006 repogit.tag_create without force still works",
          r2.get("ok") is True, r2)
finally:
    import shutil
    shutil.rmtree(_tmp, ignore_errors=True)

# ---- C-005: restore_trunk carries the serialising lock ----
with open(os.path.join(REPO, "src", "longrun", "core", "evolution.py")) as f:
    tree = ast.parse(f.read())
found = []
for node in ast.walk(tree):
    if isinstance(node, ast.FunctionDef) and node.name == "restore_trunk":
        found = [getattr(d, "attr", getattr(d, "id", "")) for d in node.decorator_list]
check("C-005 restore_trunk carries @_serialised (and @_targeted like siblings)",
      "_serialised" in found and "_targeted" in found, found)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
