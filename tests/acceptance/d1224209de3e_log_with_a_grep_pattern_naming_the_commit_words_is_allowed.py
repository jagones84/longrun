#!/usr/bin/env python3
"""d1224209de3e — `git -C <shared> log --grep='git commit'` is ALLOWED.

The second, subtler shape of the same false positive: the guard splits a segment on
whitespace and used to take ANY token equal to `git` as the invocation, so
`log --grep='git commit'` looked like a `commit` too. Here `git` IS the command (the
read `log`), and the dangerous-looking words are only the PATTERN argument — a READ
of history must never be blocked, and `log`/`grep` are in READ_SUB by contract.

This is also the case a naive "first git token wins" fix would still get wrong: the
subcommand must be read AFTER honouring `-C`, which consumes its own argument.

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


TMP = tempfile.mkdtemp(prefix="guard-g5-")
SHARED = os.path.join(TMP, "shared")
os.makedirs(SHARED)
git("init", cwd=SHARED)
git("config", "user.email", "guard@test", cwd=SHARED)
git("config", "user.name", "guard test", cwd=SHARED)
with open(os.path.join(SHARED, "a.txt"), "w", encoding="utf-8") as f:
    f.write("one\n")
git("add", "a.txt", cwd=SHARED)
git("commit", "-m", "a message that mentions git commit", cwd=SHARED)

check("E0 the fixture repo has one commit",
      git("rev-parse", "HEAD", cwd=SHARED).returncode == 0)

# ---- the reported shape -----------------------------------------------------
p = run_guard("git.run", {"args": "-C %s log --grep='git commit'" % SHARED, "repo": SHARED},
              SHARED)
check("E1 log --grep naming the commit words is ALLOWED (a read is a read)",
      p.returncode == 0, (p.returncode, p.stdout.strip()[:200]))

# ---- `-C` must still consume its own argument before the subcommand ---------
for args, label in (
        ("-C %s log --oneline" % SHARED, "log"),
        ("-C %s status --short" % SHARED, "status"),
        ("-C %s diff --stat" % SHARED, "diff"),
        ("-C %s show --stat HEAD" % SHARED, "show"),
        ("-C %s rev-parse HEAD" % SHARED, "rev-parse")):
    q = run_guard("git.run", {"args": args, "repo": SHARED}, SHARED)
    check("E2 read `%s` on the shared checkout is ALLOWED" % label,
          q.returncode == 0, (q.returncode, q.stdout.strip()[:150]))

# ---- a log whose PATTERN is the exact forbidden command --------------------
q = run_guard("shell.exec",
              {"command": "cd %s; git log --oneline --grep='git stash'" % SHARED}, SHARED)
check("E3 grep-ing history FOR the forbidden command is ALLOWED",
      q.returncode == 0, (q.returncode, q.stdout.strip()[:150]))

# ---- and the anti-vacuity twin: that command for real is still refused ----
q = run_guard("shell.exec", {"command": "git -C %s stash" % SHARED}, SHARED)
check("E4 the same words as a real invocation are still BLOCKED",
      q.returncode == 2, (q.returncode, q.stdout.strip()[:150]))

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
