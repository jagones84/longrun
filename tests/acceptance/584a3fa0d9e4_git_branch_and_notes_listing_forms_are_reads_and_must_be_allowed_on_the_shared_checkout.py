#!/usr/bin/env python3
"""584a3fa0d9e4 — `git branch` listing forms are READS on the shared checkout.

Measured 2026-12-14 (telegram, live): `git branch -vv` and
`git branch --no-merged HEAD` were REFUSED with exit 126 —
"`git branch` mints/moves a ref on the SHARED checkout" — although the guard's own
contract says "ALLOW: any READ" and `_shell_read_only`'s docstring says the listing
forms pass. `-vv`, `--no-merged`, `-a`, `-r`, `--all`, `--merged`, `--points-at`
print state; they mint nothing. An agent that cannot enumerate branches cannot
answer the operator's "what is pending?" — and the documented workaround
(`git -C <worktree> branch -vv`) reports the WORKTREE's refs, not the shared
checkout's, so it is not a workaround at all.

Root cause: `_shell_read_only('branch', …)` returned False for any positional token
it did not recognise, so `-vv`/`--no-merged`/`-a`/`-r`/`--all` all read as WRITES.
Same for `notes` with a ref argument (`git notes --ref=longrun list`) and
`git tag --points-at <sha>` — all listing/annotation forms.

The fix: a `branch`/`tag`/`notes`/`worktree`/`stash` invocation is a READ when it
carries NO write-shaped token (no `-d/-D/-m/-M/-c/-C/--delete/--move/--copy/…`),
no `--set-upstream[-to]`, and no positional that is a WRITE subcommand of that
family (branch: none — a positional IS the new branch name; notes: only
`add/copy/remove/prune` write; tag: a positional IS the new tag name; worktree:
`add/remove/move/lock/unlock/repair/prune` write; stash: only `list/show` read).

Anti-vacuity twins matter as much as the main pins: the same test proves a REAL
write (`git branch feat`, `git tag v1`, `git notes add`, `git branch -D x`) is still
refused, so a guard that allows everything cannot pass.

Deterministic and offline: throwaway `git init` repo, no network, no model, no service.
Run: python3 tests/acceptance/584a3fa0d9e4_git_branch_and_notes_listing_forms_are_reads_and_must_be_allowed_on_the_shared_checkout.py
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


TMP = tempfile.mkdtemp(prefix="guard-g7-")
SHARED = os.path.join(TMP, "shared")
os.makedirs(SHARED)
git("init", cwd=SHARED)
git("config", "user.email", "guard@test", cwd=SHARED)
git("config", "user.name", "guard test", cwd=SHARED)
with open(os.path.join(SHARED, "a.txt"), "w", encoding="utf-8") as f:
    f.write("one\n")
git("add", "a.txt", cwd=SHARED)
git("commit", "-m", "init", cwd=SHARED)

git("branch", "feature/x", cwd=SHARED)          # a real branch, for the reads to list
git("tag", "v1", cwd=SHARED)                     # a real tag

check("A0 the fixture repo has a commit, a branch and a tag",
      git("rev-parse", "HEAD", cwd=SHARED).returncode == 0)

# ---- the reported false positives -------------------------------------------
READ_CMDS = (
    ("git branch -vv", "branch -vv (the audit workhorse)"),
    ("git branch --no-merged HEAD", "branch --no-merged"),
    ("git branch --merged HEAD", "branch --merged"),
    ("git branch -a", "branch -a"),
    ("git branch -r", "branch -r"),
    ("git branch --all --list", "branch --all --list"),
    ("git tag --points-at HEAD", "tag --points-at"),
    ("git tag -l 'v*'", "tag -l"),
    ("git notes --ref=longrun list", "notes --ref list"),
    ("git worktree list", "worktree list"),
    ("git stash list", "stash list"),
)
for cmd, label in READ_CMDS:
    p = run_guard("shell.exec", {"command": cmd}, SHARED)
    check("R1 %s is ALLOWED (a read is a read)" % label,
          p.returncode == 0, (p.returncode, p.stdout.strip()[:150]))

# ---- anti-vacuity: the real writes are still refused ------------------------
WRITE_CMDS = (
    ("git branch feature/new", "branch <name> (mints a branch)"),
    ("git branch -D feature/x", "branch -D (deletes)"),
    ("git tag v2", "tag <name> (mints a tag)"),
    ("git tag -d v1", "tag -d (deletes)"),
    ("git notes add", "notes add (mints a note)"),
    ("git notes remove HEAD", "notes remove (deletes)"),
    ("git worktree add ../w2", "worktree add (mints a tree)"),
    ("git stash push -m x", "stash push (a write)"),
)
for cmd, label in WRITE_CMDS:
    p = run_guard("shell.exec", {"command": cmd}, SHARED)
    check("W1 %s is still BLOCKED" % label,
          p.returncode == 2, (p.returncode, p.stdout.strip()[:150]))

# ---- the structured-tool lane: git.run with the same listing forms ----------
for args, label in (
    ({"args": "branch -vv"}, "git.run branch -vv"),
    ({"args": "branch --no-merged HEAD"}, "git.run branch --no-merged"),
):
    q = run_guard("git.run", dict(args, repo=SHARED), SHARED)
    check("R2 %s on the shared checkout is ALLOWED" % label,
          q.returncode == 0, (q.returncode, q.stdout.strip()[:150]))

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
