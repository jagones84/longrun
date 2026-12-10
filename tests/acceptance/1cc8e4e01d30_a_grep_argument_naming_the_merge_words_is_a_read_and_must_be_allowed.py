#!/usr/bin/env python3
"""1cc8e4e01d30 — a `git ...` string inside an ARGUMENT is data, not an invocation.

Measured 2026-12-10 23:40 (operator, live):

    cd /home/jagones/Repositories/MyRepos/longrun; grep -rn 'git merge --no-ff' AGENTS.md

was REFUSED by the PreToolUse guard with exit 126 — "`git merge` on the SHARED checkout
is forbidden" — although `git` was NOT the command: the words were only an argument to
`grep`, and the file was merely being READ. The guard's own contract says
"ALLOW: any READ", so reading the documentation about merging must never be blocked;
the false positive made every agent that greps the docs or the gitevolve skill thrash.

Root cause: `_git_ops` picked the invocation with
`next(k for k, t in enumerate(toks) if t == "git")`, so ANY token equal to `git` counted
as a call. It now requires the token to be the COMMAND word of its segment (after env
assignments and wrappers such as `sudo`) or a git PATH such as `/usr/bin/git`.

The anti-vacuity checks below matter as much as the main one: a guard that allows
everything would also pass the first assertion, so the same test proves a REAL
invocation on the shared checkout is still refused.

Deterministic and offline: a throwaway `git init` repo, no network, no model, no service.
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
    """The guard the way `tools/hooks.py` drives it: payload in the env, exit code out."""
    env = dict(os.environ, LONGRUN_TOOL=tool, LONGRUN_ARGS=json.dumps(args))
    return subprocess.run([sys.executable, GUARD], cwd=cwd, env=env,
                          capture_output=True, text=True)


TMP = tempfile.mkdtemp(prefix="guard-g1-")
SHARED = os.path.join(TMP, "shared")
os.makedirs(SHARED)
git("init", cwd=SHARED)
git("config", "user.email", "guard@test", cwd=SHARED)
git("config", "user.name", "guard test", cwd=SHARED)
with open(os.path.join(SHARED, "AGENTS.md"), "w", encoding="utf-8") as f:
    f.write("# docs\nThe integrator runs a merge --no-ff.\n")
git("add", "AGENTS.md", cwd=SHARED)
git("commit", "-m", "init", cwd=SHARED)

check("A0 the fixture repo exists and has a commit",
      git("rev-parse", "HEAD", cwd=SHARED).returncode == 0)

# ---- the reported false positive -------------------------------------------
CMD = "cd %s; grep -rn 'git merge --no-ff' AGENTS.md" % SHARED
p = run_guard("shell.exec", {"command": CMD}, SHARED)
check("A1 a grep ARGUMENT naming the merge words is ALLOWED (a read is a read)",
      p.returncode == 0, (p.returncode, p.stdout.strip()[:200]))

# The same words as the COMMAND are still refused — otherwise A1 would only prove
# that the guard stopped working.
p2 = run_guard("shell.exec", {"command": "cd %s; git merge --no-ff x" % SHARED}, SHARED)
check("A2 the same words as a real COMMAND on the shared checkout are still BLOCKED",
      p2.returncode == 2, (p2.returncode, p2.stdout.strip()[:120]))

# ---- and it is not just `grep` ---------------------------------------------
for tool_cmd, label in (
        ("sed -n 's/git commit/x/p' AGENTS.md", "sed"),
        ("echo 'git commit -m hacked'", "echo"),
        ("rg 'git stash' . 2>/dev/null || true", "rg"),
        ("python3 -c \"print('git add .')\"", "python3"),
        ("cat AGENTS.md | grep 'git merge'", "cat|grep")):
    q = run_guard("shell.exec", {"command": "cd %s; %s" % (SHARED, tool_cmd)}, SHARED)
    check("A3 a %s argument naming git is ALLOWED" % label, q.returncode == 0,
          (q.returncode, q.stdout.strip()[:150]))

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
