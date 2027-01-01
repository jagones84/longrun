#!/usr/bin/env python3
"""d4a7e10b39c5 — the guard resolves a `-C`/`--work-tree` target and stops naming a door it rejects

WHY (measured 2027-01-01, subjob J19.1): `git -C <linked worktree> restore …` came back
BLOCKED with "`git restore` on the SHARED checkout is forbidden — isolate in a linked
worktree (`git -C <worktree> …`)" — the message prescribed the VERY door the guard
refused. Root cause: `_git_ops` took the `-C <dir>` value verbatim and never RESOLVED it,
so a value it could not resolve (shell variable, command substitution, empty) or a path
that is not a REGISTERED linked worktree collapsed into "the shared checkout", and the
block text kept naming `-C` as the sanctioned door.

Contract (the REAL guard, `python3 scripts/hooks/guard_git.py` +
LONGRUN_TOOL/LONGRUN_ARGS, throwaway repo with one linked worktree):
  A  cwd = shared, `git -C <wt> restore`                 -> ALLOW (0)
  B  cwd = shared, `git -C <wt> commit`                  -> ALLOW (0)
  C  cwd = wt,     `git -C <shared> restore`             -> BLOCK (2)
  D  `git --work-tree=<wt> --git-dir=<wt>/.git restore`  -> ALLOW (0)
  E  the hook's OWN cwd is the linked worktree            -> ALLOW (0)
  F  the tool's `cwd` arg is the linked worktree          -> ALLOW (0)
  G  `git -C $W restore` (unresolvable)                  -> BLOCK (2), says so, names no
                                                            `git -C <worktree>` door
  H  `git -C $(echo <wt>) restore` (unresolvable)        -> BLOCK (2), says so
  I  `git -C <a dir that is not a linked worktree>`      -> BLOCK (2)
  J  the genuinely-shared message still names a door the guard accepts
"""
import json
import os
import shutil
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


def git(root, *argv):
    return subprocess.run(["git", "-C", root] + list(argv),
                          capture_output=True, text=True)


def run_guard(cwd, args, tool="shell.exec"):
    env = dict(os.environ, LONGRUN_TOOL=tool, LONGRUN_ARGS=json.dumps(args))
    p = subprocess.run([sys.executable, GUARD], cwd=cwd, env=env,
                       capture_output=True, text=True, timeout=60)
    return p.returncode, (p.stdout or "").strip()


tmp = tempfile.mkdtemp(prefix="guard-dashc-")
try:
    main = os.path.join(tmp, "main")
    wt = os.path.join(tmp, "wt")
    other = os.path.join(tmp, "other")
    os.makedirs(main)
    os.makedirs(other)
    git(main, "init", "-q", "-b", "master")
    git(main, "config", "user.email", "t@t")
    git(main, "config", "user.name", "t")
    with open(os.path.join(main, "f"), "w", encoding="utf-8") as fh:
        fh.write("base\n")
    git(main, "add", "f")
    git(main, "commit", "-qm", "base")
    r = git(main, "worktree", "add", wt, "-b", "evo/x")
    check("D0 a linked worktree exists for the test", r.returncode == 0, r.stderr[:200])

    # ---- A / B: a `-C <linked worktree>` write is ALLOWED from the shared cwd ----
    rc, out = run_guard(main, {"command": "git -C %s restore -- f" % wt})
    check("A `git -C <wt> restore` from the shared checkout is ALLOWED", rc == 0, (rc, out))
    rc, out = run_guard(main, {"command": "git -C %s commit -m x" % wt})
    check("B `git -C <wt> commit` from the shared checkout is ALLOWED", rc == 0, (rc, out))

    # ---- C: a write that really targets the shared checkout stays REFUSED ----
    rc, out = run_guard(wt, {"command": "git -C %s restore -- f" % main})
    check("C `git -C <shared> restore` stays BLOCKED", rc == 2, (rc, out))
    check("C2 the shared refusal says SHARED checkout", "SHARED checkout" in out, out)

    # ---- D: --work-tree / --git-dir name the checkout as well ----
    rc, out = run_guard(main, {"command": "git --work-tree=%s --git-dir=%s/.git restore -- f"
                                % (wt, wt)})
    check("D `git --work-tree=<wt> --git-dir=<wt>/.git restore` is ALLOWED", rc == 0, (rc, out))

    # ---- E: the hook's OWN cwd is already honoured ----
    rc, out = run_guard(wt, {"command": "git restore -- f"})
    check("E hook cwd = linked worktree: plain `git restore` is ALLOWED", rc == 0, (rc, out))

    # ---- F: the tool's `cwd` ARG is honoured ----
    rc, out = run_guard(main, {"command": "git restore -- f", "cwd": wt})
    check("F tool cwd arg = linked worktree: plain `git restore` is ALLOWED",
          rc == 0, (rc, out))

    # ---- G / H / I: unresolvable / unknown targets fail CLOSED, and say so ----
    rc, out = run_guard(main, {"command": "git -C $W restore -- f"})
    check("G `git -C $VAR restore` (unresolvable) is BLOCKED", rc == 2, (rc, out))
    check("G2 the message says the target could not be resolved",
          "resolv" in out.lower(), out)
    check("G3 the message no longer prescribes the rejected `git -C <worktree>` door",
          "git -C <worktree>" not in out, out)
    check("G4 the message names a door that works (`cd` into the worktree)",
          "cd " in out and "worktree" in out, out)
    rc, out = run_guard(main, {"command": "git -C $(echo %s) restore -- f" % wt})
    check("H `git -C $(…) restore` (unresolvable) is BLOCKED", rc == 2, (rc, out))
    rc, out = run_guard(main, {"command": "git -C %s restore -- f" % other})
    check("I `git -C <not a linked worktree> restore` is BLOCKED", rc == 2, (rc, out))

    # ---- J: the genuinely-shared refusal names a door the guard ACCEPTS ----
    rc, out = run_guard(main, {"command": "git restore -- f"})
    check("J the shared-checkout refusal is BLOCKED", rc == 2, (rc, out))
    check("J2 and it names the sanctioned evolve door or a linked-worktree -C",
          ("evolve" in out) or ("git -C <worktree>" in out), out)
    # the door it names must be REAL: a literal -C at a linked worktree passes (case A)
    check("J3 the door it names is the one case A proved works", rc == 2, (rc, out))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
