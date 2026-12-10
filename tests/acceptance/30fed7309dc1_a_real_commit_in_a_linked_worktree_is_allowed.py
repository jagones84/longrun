#!/usr/bin/env python3
"""30fed7309dc1 — a REAL commit inside a LINKED worktree is allowed.

The guard's contract has two halves, and the fix in `_git_ops` must not cost the
second one: the shared checkout is read-only, a LINKED worktree is the owner's to
change. `_main_worktree` (2026-12-08) resolves "shared" as the FIRST entry of
`git worktree list --porcelain`, so the rule means the same wherever the agent
stands. This test drives all three admission shapes: an explicit `-C <worktree>`, a
`cd <worktree> &&`, and the caller's own cwd already inside a worktree.

Measured before/after the 2026-12-10 parser fix: unchanged — a real invocation is
recognised exactly as before, only FAKE ones (arguments of grep/sed/echo) stopped
counting.

Deterministic and offline: throwaway `git init` repo plus one linked worktree.
"""
import json
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GUARD = os.path.join(REPO, "scripts", "hooks", "guard_git.py")

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def git(*argv, cwd=None):
    return subprocess.run(["git"] + list(argv), cwd=cwd, capture_output=True, text=True)


def run_guard(tool, args, cwd):
    env = dict(os.environ, LONGRUN_TOOL=tool, LONGRUN_ARGS=json.dumps(args))
    return subprocess.run([sys.executable, GUARD], cwd=cwd, env=env,
                          capture_output=True, text=True)


TMP = tempfile.mkdtemp(prefix="guard-g3-")
SHARED = os.path.join(TMP, "shared")
os.makedirs(SHARED)
git("init", cwd=SHARED)
git("config", "user.email", "guard@test", cwd=SHARED)
git("config", "user.name", "guard test", cwd=SHARED)
with open(os.path.join(SHARED, "a.txt"), "w", encoding="utf-8") as f:
    f.write("one\n")
git("add", "a.txt", cwd=SHARED)
git("commit", "-m", "init", cwd=SHARED)

WT = os.path.join(TMP, "wt")
r = git("worktree", "add", "-b", "side", WT, cwd=SHARED)
check("C0 a linked worktree was created", r.returncode == 0, r.stderr[:200])

# ---- 1. the explicit target -------------------------------------------------
p = run_guard("shell.exec", {"command": "git -C %s commit --allow-empty -m x" % WT}, SHARED)
check("C1 git -C <worktree> commit is ALLOWED", p.returncode == 0,
      (p.returncode, p.stdout.strip()[:150]))

# ---- 2. the shell prefix ----------------------------------------------------
p = run_guard("shell.exec", {"command": "cd %s && git commit --allow-empty -m y" % WT}, SHARED)
check("C2 cd <worktree> && commit is ALLOWED (the cd sets the target)",
      p.returncode == 0, (p.returncode, p.stdout.strip()[:150]))

# ---- 3. the caller's own cwd ------------------------------------------------
p = run_guard("shell.exec", {"command": "git commit --allow-empty -m z"}, WT)
check("C3 a commit with no explicit target, cwd INSIDE the worktree, is ALLOWED",
      p.returncode == 0, (p.returncode, p.stdout.strip()[:150]))

# ---- 4. the `git` tool (not the shell) --------------------------------------
p = run_guard("git.run", {"args": "-C %s commit --allow-empty -m w" % WT, "repo": WT}, WT)
check("C4 git.run with repo=<worktree> is ALLOWED", p.returncode == 0,
      (p.returncode, p.stdout.strip()[:150]))

# ---- 5. the same shapes against the SHARED checkout must still block --------
p = run_guard("shell.exec", {"command": "git -C %s commit --allow-empty -m nope" % SHARED}, WT)
check("C5 git -C <shared> commit is still BLOCKED even from inside a worktree",
      p.returncode == 2, (p.returncode, p.stdout.strip()[:150]))

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
