#!/usr/bin/env python3
"""gitevolve GUARD — a deterministic PreToolUse hook (exit 2 = BLOCK).

Frontier harnesses impose rules with a hook that runs WITHOUT the model and lets the
exit code decide (Claude Code PreToolUse: exit 2 blocks, even under bypass mode).
Longrun has the SAME layer (`tools/hooks.py`; `tools.execute` blocks on exit 2), so
this is the ENFORCEMENT of the one rule a prose rule cannot guarantee inside a harness:
**the SHARED checkout is READ-ONLY for agents** — a write must go through a linked
worktree or the `evolve` tool, never straight onto the checkout everyone shares.

Reads `LONGRUN_TOOL` / `LONGRUN_ARGS` (JSON), runs from the shared checkout.

BLOCK (exit 2, reason on stdout):
  * `git commit`/`add`/`reset`/`checkout`/`switch`/`restore`/`clean`/`stash`/
    `cherry-pick`/`revert`/`rebase`/`merge` that target the MAIN checkout;
  * `git push` to `main`/`master` (any refspec);
  * the `git` tool's destructive verbs (`reset`, `branch_switch`, `cherry_pick`,
    `revert`, `branch_delete -f`, `worktree_remove -f`) on the main checkout.
ALLOW:
  * any READ; the `evolve` tool (it isolates by construction);
  * a command whose target is a LINKED worktree (`git -C <worktree> ...`, a path under
    the worktrees root, or `repo`/`cwd` = a linked worktree);
  * a command with NO explicit target, when the caller's own cwd is a linked worktree
    (the "main" root is the FIRST `git worktree list` entry, so what is "shared" does
    not depend on where the agent stands).
Fail-OPEN on an unparsable payload (never break an unrelated call), fail-CLOSED on a
recognised dangerous one.
"""
import json
import os
import re
import subprocess
import sys

DANGEROUS_SUB = {"commit", "add", "reset", "checkout", "switch", "restore", "clean",
                 "stash", "cherry-pick", "revert", "rebase", "merge", "rm", "mv"}
DESTRUCTIVE_VERBS = {"reset", "branch_switch", "cherry_pick", "revert"}
READ_SUB = {"status", "log", "diff", "show", "branch", "tag", "remote", "rev-parse",
            "config", "for-each-ref", "cat-file", "ls-files", "describe", "blame",
            "shortlog", "reflog", "worktree", "notes", "cherry", "merge-base", "grep"}


def _run_git(argv, cwd):
    try:
        p = subprocess.run(["git", "-C", cwd] + argv, capture_output=True,
                           text=True, timeout=8)
        return p.returncode, (p.stdout or "").strip()
    except Exception:  # noqa: BLE001 — a broken git is "no decision", never a crash
        return 1, ""


def _norm(p):
    return os.path.realpath(os.path.expanduser(str(p))) if p else ""


def _toplevel(cwd):
    """The repo toplevel of `cwd` (the cwd itself when it is not in a repo)."""
    rc, out = _run_git(["rev-parse", "--show-toplevel"], cwd)
    return _norm(out) if rc == 0 and out else _norm(cwd)


def _main_worktree(cwd):
    """The SHARED checkout: the FIRST entry of `git worktree list`.

    2026-12-08 (measured): the guard resolved the "main" root with
    `rev-parse --show-toplevel`, so when an agent's cwd WAS a linked worktree the
    worktree became "main" and every `git commit`/`checkout` inside it was BLOCKED —
    the opposite of the documented ALLOW. `worktree list` always names the shared
    checkout first, whatever the cwd, so the rule means the same in both places.
    """
    rc, out = _run_git(["worktree", "list", "--porcelain"], cwd)
    if rc == 0:
        for ln in out.splitlines():
            if ln.startswith("worktree "):
                return _norm(ln[len("worktree "):])
    return _toplevel(cwd)


def _linked_worktrees(main):
    rc, out = _run_git(["worktree", "list", "--porcelain"], main)
    if rc != 0:
        return set()
    return {_norm(ln[len("worktree "):]) for ln in out.splitlines()
            if ln.startswith("worktree ")}


def _block(reason):
    sys.stdout.write("BLOCKED by the gitevolve guard: " + reason + "\n")
    return 2


def _truthy(v):
    return v is True or str(v).strip().lower() in ("1", "true", "yes", "on")


def _git_ops(text):
    """Yield (target, sub, segment) for every `git ...` invocation in a shell string."""
    ops = []
    for seg in re.split(r"\s*(?:;|&&|\|\||\||\n)\s*", text):
        toks = seg.replace("`", " ").split()
        if not toks:
            continue
        i = next((k for k, t in enumerate(toks) if t == "git"), -1)
        if i < 0:
            continue
        rest, target, j = toks[i + 1:], None, 0
        while j < len(rest):
            t = rest[j]
            if t == "-C" and j + 1 < len(rest):
                target = rest[j + 1]
                j += 2
                continue
            if t.startswith("-C") and len(t) > 2:
                target = t[2:]
                j += 1
                continue
            if t in ("-c", "--config-env", "--git-dir", "--work-tree") and j + 1 < len(rest):
                j += 2
                continue
            if t.startswith("-"):
                j += 1
                continue
            break
        sub = rest[j] if j < len(rest) else ""
        ops.append((target, sub, seg))
    return ops


def _is_linked(target, main, linked):
    real = _norm(target) if target else main
    return real != main and real in linked


def _decide_op(target, sub, seg, main, linked):
    s = (sub or "").lower()
    if not s:
        return 0
    if s == "push":
        # never push to main/master from an agent (any refspec / --all to those)
        tail = seg.split("push", 1)[1] if "push" in seg else ""
        if re.search(r"\b(main|master)\b", tail):
            return _block("pushing to main/master is forbidden — experiments stay LOCAL "
                          "or on a private fork (see the gitevolve skill).")
        return 0
    if s in DANGEROUS_SUB:
        if _is_linked(target, main, linked):
            return 0  # a linked worktree is the owner's to change
        if s in ("commit", "add"):
            return _block("the SHARED checkout is READ-ONLY for agents — commit inside a "
                          "linked worktree (`git -C <worktree> …`) or use the `evolve` tool "
                          "(`evolve{commit}`). See the gitevolve skill.")
        return _block("`git %s` on the SHARED checkout is forbidden — isolate in a linked "
                      "worktree (`git -C <worktree> …`). See the gitevolve skill." % s)
    return 0


def _guard_git(args, tool, main, linked, here):
    verb = str(args.get("action") or "").strip()
    if not verb:
        verb = tool.split(".", 1)[1] if "." in tool else "run"
    if verb == "run":
        text = str(args.get("args") or "")
        # The command's IMPLICIT target is where the caller stands, not the shared
        # checkout: an agent whose cwd is its own worktree is allowed to write there.
        target_default = _norm(args.get("repo") or args.get("cwd") or here)
        code = 0
        for target, sub, seg in _git_ops("git " + text):
            code = _decide_op(target or target_default, sub, seg, main, linked) or code
        return code
    target = _norm(args.get("repo")) if args.get("repo") else here
    if verb in DESTRUCTIVE_VERBS or (
            verb in ("branch_delete", "worktree_remove") and _truthy(args.get("force"))):
        if target != main and target in linked:
            return 0
        return _block("`git.%s` on the SHARED checkout is forbidden — isolate in a linked "
                      "worktree or use the `evolve` tool. See the gitevolve skill." % verb)
    return 0


def _guard_shell(args, main, linked, here):
    cmd = str(args.get("command") or "")
    code = 0
    for target, sub, seg in _git_ops(cmd):
        code = _decide_op(target or here, sub, seg, main, linked) or code
    return code


def main():
    tool = (os.environ.get("LONGRUN_TOOL") or "").strip()
    base = tool.split(".", 1)[0]
    if base not in ("git", "shell"):
        return 0
    try:
        args = json.loads(os.environ.get("LONGRUN_ARGS") or "{}")
    except Exception:  # noqa: BLE001 — fail-open on an unparsable payload
        return 0
    cwd = os.getcwd()
    here = _toplevel(cwd)
    main_root = _main_worktree(cwd)
    linked = _linked_worktrees(main_root)
    if base == "git":
        return _guard_git(args, tool, main_root, linked, here)
    return _guard_shell(args, main_root, linked, here)


if __name__ == "__main__":
    sys.exit(main())
