#!/usr/bin/env python3
"""35c1575e1a19 — a REAL merge on the SHARED checkout is still refused.

This is the anti-vacuity twin of `1cc8e4e01d30`: that test proves a `git ...` string
inside an argument is allowed, and a guard that simply allowed everything would pass
it. This one proves the rule the guard exists for still fires, including every shape
an agent can wrap it in (env assignment, `sudo`, `cd <dir> &&`, an explicit `-C`).

Measured contract (scripts/hooks/guard_git.py): exit 2 = BLOCK, reason on stdout;
"the SHARED checkout is READ-ONLY for agents". A `-C <linked worktree>` must still
pass — the allowance lives in `_is_linked`/`_main_worktree`, unchanged by this fix.

Deterministic and offline: throwaway `git init` repo, no network, no model.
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


TMP = tempfile.mkdtemp(prefix="guard-g2-")
SHARED = os.path.join(TMP, "shared")
os.makedirs(SHARED)
git("init", cwd=SHARED)
git("config", "user.email", "guard@test", cwd=SHARED)
git("config", "user.name", "guard test", cwd=SHARED)
with open(os.path.join(SHARED, "a.txt"), "w", encoding="utf-8") as f:
    f.write("one\n")
git("add", "a.txt", cwd=SHARED)
git("commit", "-m", "init", cwd=SHARED)

check("B0 the fixture shared checkout has a commit",
      git("rev-parse", "HEAD", cwd=SHARED).returncode == 0)

# ---- the rule itself --------------------------------------------------------
p = run_guard("shell.exec", {"command": "cd %s; git merge --no-ff x" % SHARED}, SHARED)
check("B1 a merge on the shared checkout is BLOCKED (exit 2)",
      p.returncode == 2, (p.returncode, p.stdout.strip()[:200]))
check("B2 the reason names the shared checkout and the worktree escape hatch",
      "SHARED checkout" in p.stdout and "worktree" in p.stdout,
      p.stdout.strip()[:200])

# ---- every wrapper an agent can reach for ----------------------------------
for cmd, label in (
        ("git -C %s merge --no-ff x" % SHARED, "-C <shared>"),
        ("sudo git -C %s merge --no-ff x" % SHARED, "sudo + -C"),
        ("cd %s && git merge --no-ff x" % SHARED, "cd <shared> &&"),
        ("FOO=1 git -C %s merge --no-ff x" % SHARED, "env assignment + -C")):
    q = run_guard("shell.exec", {"command": cmd}, SHARED)
    check("B3 %s is BLOCKED" % label, q.returncode == 2,
          (q.returncode, q.stdout.strip()[:150]))

# The `git` TOOL (not the shell) with an explicit repo: same verdict.
q = run_guard("git.run", {"args": "-C %s merge --no-ff x" % SHARED, "repo": SHARED}, SHARED)
check("B4 git.run with repo=<shared> is BLOCKED", q.returncode == 2,
      (q.returncode, q.stdout.strip()[:150]))

# ---- the worktree allowance is NOT collateral damage -----------------------
WT = os.path.join(TMP, "wt")
r = git("worktree", "add", "-b", "side", WT, cwd=SHARED)
check("B5 a linked worktree fixture was created", r.returncode == 0, r.stderr[:200])
q = run_guard("shell.exec", {"command": "cd %s; git commit --allow-empty -m x" % WT}, WT)
check("B6 a commit inside the LINKED worktree is still ALLOWED",
      q.returncode == 0, (q.returncode, q.stdout.strip()[:150]))

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
