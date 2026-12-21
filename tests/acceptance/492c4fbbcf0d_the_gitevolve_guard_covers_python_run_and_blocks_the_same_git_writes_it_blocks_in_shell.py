#!/usr/bin/env python3
"""492c4fbbcf0d — the gitevolve guard covers python run and blocks the same git writes it blocks in shell

WHY (autodebug 20261219-1352, measured live): `shell.exec` refused
`git worktree remove --force <path>` from the shared checkout (PreToolUse
gitevolve guard, exit 126) — the SAME command inside a `python.run` snippet
ran clean (rc 0) and pruned the tree. The hook matcher covered only
`git|shell`, so the guard was advisory: the backend an agent happened to pick
decided whether the shared-checkout boundary existed.

PIN (the hook run as the harness runs it — `LONGRUN_TOOL`/`LONGRUN_ARGS` env,
cwd = the caller — against a real repo with a real linked worktree):
  A  shared cwd, snippet spawns `git worktree remove --force <wt>` -> BLOCK (2)  [the incident]
  B  shared cwd, snippet spawns `git commit` (string form)         -> BLOCK (2)
  C  shared cwd, snippet spawns ["git", "reset", "--hard"]         -> BLOCK (2)  [list form]
  D  shared cwd, snippet spawns `git -C <worktree> commit`         -> ALLOW (0)
  E  worktree cwd, snippet spawns `git commit` via os.system       -> ALLOW (0)
  F  shared cwd, snippet spawns `git status` (a READ)              -> ALLOW (0)
  G  shared cwd, `git commit` appears only as DATA (a print)       -> ALLOW (0)
  H  shared cwd, snippet spawns no git at all                      -> ALLOW (0)
  I  shared cwd, snippet spawns `git push origin master`           -> BLOCK (2)
  J  shared cwd, unparsable snippet                                -> ALLOW (0)  [fail-open]

Run: python3 tests/acceptance/492c4fbbcf0d_the_gitevolve_guard_covers_python_run_and_blocks_the_same_git_writes_it_blocks_in_shell.py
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


def run_hook(cwd, code):
    env = dict(os.environ)
    env["LONGRUN_TOOL"] = "python.run"
    env["LONGRUN_ARGS"] = json.dumps({"code": code})
    p = subprocess.run([sys.executable, HOOK], cwd=cwd, env=env,
                       capture_output=True, text=True, timeout=60)
    return p.returncode, (p.stdout or "").strip()


if not shutil.which("git"):
    print("SKIP git: not installed (the guard cannot be exercised here)")
    sys.exit(0)

tmp = tempfile.mkdtemp(prefix="sf-guard-py-")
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

    rc, out = run_hook(main, "import subprocess\n"
                       "subprocess.run('git worktree remove --force %s', shell=True)" % wt)
    check("A SHARED cwd: snippet spawning `git worktree remove` is BLOCKED (the incident)",
          rc == 2, (rc, out))
    rc, out = run_hook(main, "import subprocess\n"
                       "subprocess.run('git commit -m x', shell=True)")
    check("B SHARED cwd: snippet spawning `git commit` is BLOCKED", rc == 2, (rc, out))
    rc, out = run_hook(main, "import subprocess\n"
                       "subprocess.run(['git', 'reset', '--hard'])")
    check("C SHARED cwd: list-form ['git', 'reset', '--hard'] is BLOCKED", rc == 2, (rc, out))
    rc, out = run_hook(main, "import subprocess\n"
                       "subprocess.run('git -C %s commit -m x', shell=True)" % wt)
    check("D SHARED cwd: explicit `-C <worktree>` write is ALLOWED", rc == 0, (rc, out))
    rc, out = run_hook(wt, "import os\nos.system('git commit -m x')")
    check("E WORKTREE cwd: `git commit` via os.system is ALLOWED", rc == 0, (rc, out))
    rc, out = run_hook(main, "import subprocess\n"
                       "subprocess.run('git status', shell=True)")
    check("F SHARED cwd: a READ (`git status`) is ALLOWED", rc == 0, (rc, out))
    rc, out = run_hook(main, "print('git commit is a write, this is only data')")
    check("G SHARED cwd: `git commit` as DATA (a print) is ALLOWED", rc == 0, (rc, out))
    rc, out = run_hook(main, "import subprocess\nsubprocess.run('ls', shell=True)")
    check("H SHARED cwd: no git at all is ALLOWED", rc == 0, (rc, out))
    rc, out = run_hook(main, "import subprocess\n"
                       "subprocess.run('git push origin master', shell=True)")
    check("I SHARED cwd: snippet spawning `git push origin master` is BLOCKED",
          rc == 2, (rc, out))
    rc, out = run_hook(main, "def broken(:\n  pass")
    check("J SHARED cwd: unparsable snippet fail-opens (ALLOW)", rc == 0, (rc, out))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
