#!/usr/bin/env python3
"""4973cde95563 — the gitevolve guard allows a git write inside a linked worktree and blocks the shared checkout

WHY (measured 2026-12-08): the hook resolved the "main" root with
`git rev-parse --show-toplevel`, so when an agent's cwd WAS its own linked worktree
the worktree BECAME "main" and every `git commit`/`checkout` inside it was BLOCKED —
the exact opposite of the documented ALLOW ("a command whose target is a LINKED
worktree"). The rule must mean the same wherever the agent stands: "shared" is the
FIRST `git worktree list` entry, and a command with no explicit target belongs to the
caller's own toplevel.

Contract (a real repo with a real linked worktree, the hook run as the harness runs it —
`LONGRUN_TOOL`/`LONGRUN_ARGS` env, cwd = the caller):
  A  cwd = shared checkout, `git commit`                      -> BLOCK (2)
  B  cwd = linked worktree,  `git commit`                     -> ALLOW (0)
  C  cwd = linked worktree,  `git checkout master`            -> ALLOW (0)
  D  cwd = shared checkout, `git -C <worktree> commit`        -> ALLOW (0)
  E  cwd = linked worktree,  `git -C <shared> commit`         -> BLOCK (2)
  F  cwd = shared checkout, `git push origin master`          -> BLOCK (2)
  G  any cwd,               a READ (`git status`)             -> ALLOW (0)

Run: python3 tests/acceptance/4973cde95563_the_gitevolve_guard_allows_a_git_write_inside_a_linked_worktree_and_blocks_the_shared_checkout.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HOOK = os.path.join(REPO, "scripts", "hooks", "guard_git.py")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def run_hook(cwd, command, tool="shell"):
    env = dict(os.environ)
    env["LONGRUN_TOOL"] = tool
    env["LONGRUN_ARGS"] = '{"command": %s}' % json.dumps(command)
    p = subprocess.run([sys.executable, HOOK], cwd=cwd, env=env,
                       capture_output=True, text=True, timeout=60)
    return p.returncode, (p.stdout or "").strip()


if not shutil.which("git"):
    print("SKIP git: not installed (the guard cannot be exercised here)")
    sys.exit(0)

tmp = tempfile.mkdtemp(prefix="sf-guard-")
try:
    main = os.path.join(tmp, "main")
    wt = os.path.join(tmp, "wt")
    os.makedirs(main)

    def g(root, *args):
        return subprocess.run(["git", "-C", root] + list(args),
                              capture_output=True, text=True)

    g(main, "init", "-q", "-b", "master")
    g(main, "config", "user.email", "t@t")
    g(main, "config", "user.name", "t")
    with open(os.path.join(main, "f"), "w") as fh:
        fh.write("base\n")
    g(main, "add", "f")
    g(main, "commit", "-qm", "base")
    g(main, "worktree", "add", wt, "-b", "evo/x")

    rc, out = run_hook(main, "git commit -m x")
    check("A cwd = SHARED checkout: `git commit` is BLOCKED", rc == 2, (rc, out))
    rc, out = run_hook(wt, "git commit -m x")
    check("B cwd = LINKED worktree: `git commit` is ALLOWED (was blocked)", rc == 0, (rc, out))
    rc, out = run_hook(wt, "git checkout master")
    check("C cwd = LINKED worktree: `git checkout` is ALLOWED (was blocked)", rc == 0, (rc, out))
    rc, out = run_hook(main, "git -C %s commit -m x" % wt)
    check("D from the shared checkout, an explicit `-C <worktree>` write is ALLOWED",
          rc == 0, (rc, out))
    rc, out = run_hook(wt, "git -C %s commit -m x" % main)
    check("E from a worktree, an explicit `-C <shared>` write is BLOCKED", rc == 2, (rc, out))
    rc, out = run_hook(main, "git push origin master")
    check("F pushing to master is still BLOCKED", rc == 2, (rc, out))
    rc, out = run_hook(wt, "git status")
    check("G a READ is always ALLOWED", rc == 0, (rc, out))
    rc, out = run_hook(wt, "git.commit", tool="git.commit")
    check("H the `git` TOOL's write verb defaults to the caller's own worktree (ALLOWED)",
          rc == 0, (rc, out))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
