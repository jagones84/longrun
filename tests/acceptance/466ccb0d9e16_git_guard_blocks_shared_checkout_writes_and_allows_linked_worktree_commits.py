#!/usr/bin/env python3
"""466ccb0d9e16 — the gitevolve GUARD enforces "the shared checkout is READ-ONLY for agents".

WHY: the rule lived only as prose in the skill; an agent (or a hand) could still commit
onto / reset the shared checkout, which is how dirty work and swept edits happened. This
is the deterministic gate frontier harnesses use (Claude Code PreToolUse: exit 2 BLOCKS):
`scripts/hooks/guard_git.py`, wired as a PreToolUse hook in `config/hooks.yaml`.
`tools.execute` already turns exit 2 into a blocked call.

Contract:
  BLOCK (exit 2) git commit/add/reset/checkout/switch/clean/stash/… on the MAIN checkout,
                 and `push` to main/master;
  ALLOW (exit 0) reads, the `evolve` tool, and any command whose target is a LINKED worktree.

Run: python3 tests/acceptance/466ccb0d9e16_git_guard_blocks_shared_checkout_writes_and_allows_linked_worktree_commits.py
"""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GUARD = os.path.join(REPO, "scripts", "hooks", "guard_git.py")
HOOKS_YAML = os.path.join(REPO, "config", "hooks.yaml")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def git(root, *argv):
    return subprocess.run(["git", "-C", root] + list(argv), capture_output=True, text=True)


def guard(cwd, tool, args):
    env = dict(os.environ)
    env["LONGRUN_TOOL"] = tool
    env["LONGRUN_ARGS"] = json.dumps(args)
    p = subprocess.run([sys.executable, GUARD], cwd=cwd, env=env,
                       capture_output=True, text=True, timeout=20)
    return p.returncode, (p.stdout or p.stderr or "").strip()


_TMP = tempfile.mkdtemp(prefix="sf-guard-")
try:
    main = os.path.join(_TMP, "r")
    os.makedirs(main, exist_ok=True)
    git(main, "init", "-q", "-b", "main")
    git(main, "config", "user.email", "t@t")
    git(main, "config", "user.name", "t")
    with open(os.path.join(main, "f.txt"), "w") as f:
        f.write("base\n")
    git(main, "add", "f.txt")
    git(main, "commit", "-qm", "base")
    wt = os.path.join(_TMP, "wt")
    add = git(main, "worktree", "add", wt, "-b", "evo/x")
    check("setup: a linked worktree exists", add.returncode == 0, add.stderr)

    # ---- BLOCK: writes straight onto the SHARED checkout -------------------
    code, why = guard(main, "git", {"action": "reset", "ref": "HEAD"})
    check("A1 git.reset on the main checkout is BLOCKED", code == 2, (code, why))
    code, why = guard(main, "git", {"action": "run", "args": "commit -m x"})
    check("A2 a raw commit on the main checkout is BLOCKED", code == 2, (code, why))
    code, why = guard(main, "shell", {"command": "git checkout main"})
    check("A3 a shell `git checkout` on the main checkout is BLOCKED", code == 2, (code, why))
    code, why = guard(main, "shell", {"command": "git push origin main"})
    check("A4 `git push origin main` is BLOCKED", code == 2, (code, why))
    code, why = guard(main, "git", {"action": "branch_switch", "name": "x"})
    check("A5 git.branch_switch (moves the shared tree) is BLOCKED", code == 2, (code, why))

    # ---- ALLOW: reads, linked-worktree targets, the evolve tool ------------
    code, why = guard(main, "git", {"action": "run", "args": "status"})
    check("B1 a READ (git status) is allowed", code == 0, (code, why))
    code, why = guard(main, "git", {"action": "run", "args": "commit -m x", "repo": wt})
    check("B2 a commit targeting the LINKED worktree is allowed", code == 0, (code, why))
    code, why = guard(main, "shell", {"command": "git -C %s commit -m x" % wt})
    check("B3 a shell `git -C <worktree> commit` is allowed", code == 0, (code, why))
    code, why = guard(main, "evolve", {"action": "commit", "name": "x"})
    check("B4 the `evolve` tool is always allowed (it isolates)", code == 0, (code, why))

    # ---- WIRED as a real PreToolUse hook -----------------------------------
    with io.open(HOOKS_YAML, encoding="utf-8") as f:
        y = f.read()
    check("C1 config/hooks.yaml wires the guard as a PreToolUse hook",
          "guard_git.py" in y and "PreToolUse" in y, y[-200:])
finally:
    shutil.rmtree(_TMP, ignore_errors=True)

ok = sum(RESULTS)
print("\n%d/%d PASS" % (ok, len(RESULTS)))
sys.exit(0 if ok == len(RESULTS) else 1)
