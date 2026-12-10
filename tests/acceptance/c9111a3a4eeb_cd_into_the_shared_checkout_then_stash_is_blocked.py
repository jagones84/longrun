#!/usr/bin/env python3
"""c9111a3a4eeb — `cd <shared> && git stash` is BLOCKED.

The interesting case for the 2026-12-10 parser fix: the guard used to judge an
implicit target by the CALLER's working directory, so an agent standing in its own
worktree could `cd` into the shared checkout and run a write there — the `cd` moved
the shell but not the guard's mind. `_git_ops(text, base=...)` now TRACKS `cd`/`pushd`:
a segment that only changes directory sets the implicit target of the FOLLOWING
segments, so the verdict follows the shell.

Why it matters: `stash` is in DANGEROUS_SUB, and the whole point of the guard is that
uncommitted work on the shared checkout is never moved by an agent. A `cd` prefix must
not be the hole that lets it through.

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


TMP = tempfile.mkdtemp(prefix="guard-g4-")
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
check("D0 a linked worktree was created", r.returncode == 0, r.stderr[:200])

# ---- the reported shape, run from the WORKTREE (the trap) -------------------
p = run_guard("shell.exec", {"command": "cd %s && git stash" % SHARED}, WT)
check("D1 cd <shared> && git stash is BLOCKED even when the caller stands in a worktree",
      p.returncode == 2, (p.returncode, p.stdout.strip()[:200]))
check("D2 the reason names stash and the shared checkout",
      "stash" in p.stdout and "SHARED checkout" in p.stdout, p.stdout.strip()[:200])

# ---- and the mirror image: cd into the WORKTREE is allowed ------------------
p = run_guard("shell.exec", {"command": "cd %s && git stash" % WT}, SHARED)
check("D3 cd <worktree> && git stash is ALLOWED (a worktree is the owner's)",
      p.returncode == 0, (p.returncode, p.stdout.strip()[:200]))

# ---- other DANGEROUS_SUB verbs behind the same `cd` ------------------------
for verb in ("reset --hard", "checkout -- .", "clean -fd", "restore ."):
    q = run_guard("shell.exec", {"command": "cd %s && git %s" % (SHARED, verb)}, WT)
    check("D4 cd <shared> && git %s is BLOCKED" % verb.split()[0],
          q.returncode == 2, (q.returncode, q.stdout.strip()[:150]))

# ---- a `cd` that is only PROSE stays allowed -------------------------------
q = run_guard("shell.exec", {"command": "echo 'cd %s && git stash'" % SHARED}, WT)
check("D5 quoting that sentence inside echo is still ALLOWED (data, not a command)",
      q.returncode == 0, (q.returncode, q.stdout.strip()[:150]))

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
