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
  * `git commit`/`add`/`reset`/`checkout`/`switch`/`restore`/`clean`/
    `cherry-pick`/`revert`/`rebase`/`merge` that target the MAIN checkout
    (read-only `stash list`/`show` passes; other stash forms stay blocked);
  * shell `git branch`/`tag`/`notes`/`worktree` that MINT or move a ref on the
    MAIN checkout (bare `branch`, `tag -l`, `worktree list`, `notes list` pass);
  * `git push` to `main`/`master`/`Experimental-Refactor` (any refspec), and
    `push --all`/`--mirror`/`--tags`/`HEAD` from anywhere;
  * the `git` tool's destructive verbs (`reset`, `branch_switch`, `cherry_pick`,
    `revert`, `branch_delete`, `worktree_remove`) on the main checkout;
  * the `git` tool's ref-minting verbs (`tag_create`, `tag_delete`,
    `branch_create`, `branch_rename`, `note_add`, `worktree_add`, `fork`) on the
    main checkout — tags/branches/notes/worktrees are minted in a linked
    worktree or via the `evolve` tool, never straight onto the shared tree;
    a forced `tag_create` (moving a tag) is refused from ANY checkout.
  * the same git writes smuggled inside a `python.run` snippet (autodebug
    20261219-1352): the command strings a snippet hands to a process spawner
    (`subprocess.*`, `os.system`, …) are judged by the very same rules — the
    guard is a boundary, not advice that one backend may skip.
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
DESTRUCTIVE_VERBS = {"reset", "branch_switch", "cherry_pick", "revert",
                     "branch_delete", "worktree_remove"}
#: Structured `git.*` verbs that mint/move a REF on the checkout they target:
#: allowed only inside a linked worktree, never on the shared checkout.
TRUNK_BLOCKED_VERBS = {"tag_create", "tag_delete", "branch_create",
                       "branch_rename", "note_add", "worktree_add", "fork"}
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


#: A `-C`/`--work-tree` value the guard cannot read statically (a shell variable or a
#: command substitution). A SENTINEL, never a path: it can never equal a linked
#: worktree, so the invocation fails CLOSED instead of being read as the shared checkout.
_UNRESOLVED = "\x00unresolved"

#: Every subcommand that can WRITE the checkout it targets — `_decide_op`'s write set.
_WRITE_SUBS = DANGEROUS_SUB | {"branch", "tag", "notes", "worktree", "stash", "push"}


def _unresolvable(val):
    """True when a `-C`/`--work-tree` value depends on the shell at run time.

    2027-01-01 (J19.1): `git -C $(echo <dir>) restore` used to fail OPEN — the token
    after `-C` was `$(echo`, the real subcommand sat two tokens later and `_git_ops`
    read the masked token as the subcommand, so a write on the shared checkout passed.
    """
    return (not val) or any(c in val for c in "$`()")


def _target_from_flag(val, kind):
    """The checkout a `--work-tree`/`--git-dir` value names, or `_UNRESOLVED`.

    `--work-tree=<dir>` names the checkout itself; `--git-dir=<dir>/.git` names its
    admin dir, which for a linked worktree sits INSIDE the worktree, so its parent IS
    the checkout. Any deeper admin path stays unresolved (fail-closed).
    """
    if _unresolvable(val):
        return _UNRESOLVED
    if kind == "--git-dir" and os.path.basename(val.rstrip("/")) == ".git":
        return os.path.dirname(val.rstrip("/"))
    return val


def _resolve_target(target, ctx):
    """Resolve a relative `-C`/`--work-tree` value against the segment's own directory."""
    if not target:
        return target
    if _unresolvable(target):
        return _UNRESOLVED
    if not os.path.isabs(os.path.expanduser(target)) and ctx:
        return os.path.join(ctx, target)
    return target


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


# A shell segment's COMMAND may be preceded by wrappers and env assignments. Those
# words are NOT the command: `sudo git commit` runs git, `grep 'git commit'` does not.
_WRAPPERS = {"sudo", "env", "command", "time", "nohup", "exec", "nice", "stdbuf",
             "builtin"}
# Wrapper flags that CONSUME the next token (`sudo -u root git …`, `env -u K git …`).
_WRAP_ARG = {"-u", "--user", "-g", "--group", "-p", "--prompt", "-C", "--chdir",
             "-h", "--host", "-r", "--role", "-t", "--type", "-U", "--other-user",
             "--unset"}
_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
# The COMMAND word must BE git — `git`, `git.exe`, or a path ending in it. `digit`,
# `git-lfs`, `grep` are different commands and never a git invocation.
_GIT_WORD = re.compile(r"(?:^|/)(?:git|git\.exe)$")


def _cmd_start(toks):
    """Index of the first token that is the COMMAND (skip assignments + wrappers)."""
    k = 0
    while k < len(toks):
        t = toks[k]
        if _ASSIGN.match(t):
            k += 1
            continue
        if t in _WRAPPERS:
            k += 1
            while k < len(toks) and toks[k].startswith("-"):
                k += 2 if toks[k] in _WRAP_ARG and k + 1 < len(toks) else 1
            continue
        break
    return k


def _git_ops(text, base=None):
    """Yield (target, sub, segment) for every REAL `git` invocation in `text`.

    2026-12-10 (measured, subjob J169.1): this used
    `next(k for k, t in enumerate(toks) if t == "git")`, so ANY token equal to `git`
    counted as an invocation — `grep -rn 'git merge --no-ff' AGENTS.md` was parsed as a
    real `merge` and BLOCKED with exit 126, a pure READ refused by the guard whose own
    contract says `ALLOW: any READ`. The words `git merge` inside an argument of
    grep/sed/echo/rg/python3/cat are DATA, not a call: a token is an invocation ONLY
    when it is the COMMAND word of its segment (after env assignments and wrappers) or
    a git PATH such as `/usr/bin/git`.

    `base` (a directory) turns on `cd` tracking: a segment that only changes directory
    sets the implicit target of the FOLLOWING segments, so `cd <shared> && git stash`
    is judged against <shared> and never against the caller's own working directory.
    """
    ops = []
    ctx = _norm(base) if base else None
    for seg in re.split(r"\s*(?:;|&&|\|\||\||\n)\s*", text):
        toks = seg.replace("`", " ").split()
        if not toks:
            continue
        k = _cmd_start(toks)
        if k >= len(toks):
            continue
        if toks[k] in ("cd", "pushd") and k + 1 < len(toks) and ctx:
            nxt = toks[k + 1]
            if not nxt.startswith("-"):
                ctx = _norm(os.path.join(ctx, os.path.expanduser(nxt)))
                continue
        if not _GIT_WORD.search(toks[k]):
            continue
        rest, target, tree, j = toks[k + 1:], None, None, 0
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
            if t in ("--git-dir", "--work-tree") and j + 1 < len(rest):
                tree = _target_from_flag(rest[j + 1], t)
                j += 2
                continue
            if t.startswith("--git-dir=") or t.startswith("--work-tree="):
                tree = _target_from_flag(t.split("=", 1)[1], t.split("=", 1)[0])
                j += 1
                continue
            if t in ("-c", "--config-env") and j + 1 < len(rest):
                j += 2
                continue
            if t.startswith("-"):
                j += 1
                continue
            break
        sub = rest[j] if j < len(rest) else ""
        final = _resolve_target(tree or target or ctx, ctx)
        if final == _UNRESOLVED and sub not in _WRITE_SUBS:
            # a command substitution hides the subcommand from its token position
            sub = next((x for x in rest[j:] if x in _WRITE_SUBS), sub)
        ops.append((final, sub, seg))
    return ops


def _is_linked(target, main, linked):
    real = _norm(target) if target else main
    return real != main and real in linked


def _merge_head_exists(target):
    """True only while a merge is actually paused in `target` (MERGE_HEAD)."""
    if not target:
        return False
    rc, out = _run_git(["rev-parse", "--verify", "--quiet", "MERGE_HEAD"], _norm(target))
    return rc == 0 and bool(out)


def _configured_merge_branch(target):
    """The integration branch `evolve.merge` targets, or None if unknown.

    Resolution mirrors evolution._cfg_self(): the LONGRUN_EVO_MERGE env var
    wins, else the `evo.merge_branch` key in <repo>/config/tools.yaml, else
    the shipped default. The guard is a standalone hook (no longrun imports),
    so the yaml is read with a tiny line scan — only the first `merge_branch:`
    under a top-level `evo:` block counts.
    """
    env = (os.environ.get("LONGRUN_EVO_MERGE") or "").strip()
    if env:
        return env
    try:
        cfg = os.path.join(_norm(target) if target else "", "config", "tools.yaml")
        in_evo = False
        with open(cfg) as f:
            for ln in f:
                if not ln.strip() or ln.lstrip().startswith("#"):
                    continue
                if not ln[0].isspace():
                    in_evo = ln.strip().rstrip(":") == "evo"
                    continue
                if in_evo:
                    m = re.match(r"\s*merge_branch\s*:\s*(\S+)", ln)
                    if m:
                        return m.group(1).strip("\"'")
    except Exception:  # noqa: BLE001 — unreadable config falls through to default
        pass
    return "Experimental-Refactor"


def _on_merge_branch(target):
    """True only when `target` is checked out on the configured merge branch.

    Tightens the bare `git merge --abort` door: a paused merge on ANY other
    branch of the shared checkout stays blocked. NOTE the missing check:
    this hook cannot apply evolution.abort_op's ancestor test (MERGE_HEAD
    must be an ancestor of evo/<name>) — a shell `git merge --abort` carries
    no experiment name to test against. The sanctioned, ancestor-checked
    path is the `evolve` tool (`evolve.abort`); the shell door below is only
    the narrow recovery for a paused INTEGRATION merge on the merge branch
    itself, where aborting merely restores the pre-merge state.
    """
    if not target:
        return False
    rc, out = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], _norm(target))
    if rc != 0 or not out or out == "HEAD":
        return False
    return out == _configured_merge_branch(target)


def _rest_after(seg, sub):
    """Tokens after the SUB word of a shell segment (first match, lowercase)."""
    toks = seg.replace("`", " ").split()
    for i, t in enumerate(toks):
        if t.lower() == sub:
            return toks[i + 1:]
    return []


#: Shell flags that REWRITE branch state (`-d` deletes, `-m` renames, …).
_BRANCH_WRITE = {"-d", "-D", "--delete", "-m", "-M", "--move", "-c", "-C",
                 "--copy", "--edit-description", "-u", "--unset-upstream"}


def _shell_read_only(sub, seg):
    """True when a shell `git branch/tag/notes/worktree/stash` is a pure READ.

    Those subcommands mint refs too (`branch <name>`, `tag <name>`, `notes
    add`, `worktree add/remove`), so on the shared checkout the READ forms pass
    and the WRITE forms are blocked. Measured 2026-12-14 (telegram): `-vv`,
    `--no-merged`, `--merged`, `--points-at`, `-a`, `-r`, `--all` are all READS —
    they print state and mint nothing — but the branch case treated any
    unrecognised positional as a write and blocked them. A token is a WRITE
    marker only when it is a write flag or a WRITE subcommand of that family;
    every other token is read-shaped and passes.
    """
    rest = _rest_after(seg, sub)
    # Flags that CONSUME the next token (`-l 'v*'`, `show -p stash@{0}`, `-p v1`):
    # the value is DATA, never a write marker — skip it so a glob pattern or a
    # rev argument is not read as a positional write.
    _CONSUME = {"-l", "--list", "-n", "-p", "--patch", "--format", "--ref",
                "--points-at", "--merged", "--no-merged", "--contains",
                "--with", "--without", "--column", "--sort"}
    toks = []
    i = 0
    while i < len(rest):
        t = rest[i]
        if t in _CONSUME and i + 1 < len(rest):
            i += 2
            continue
        toks.append(t)
        i += 1
    rest = toks
    if sub == "branch":
        # `-vv`, `-a`, `-r`, `--all`, `--merged`, `--no-merged` are reads; a
        # write is a write FLAG (`-d/-D/-m/...`) or a positional (the new name).
        if any(t in _BRANCH_WRITE or t.startswith("--set-upstream") for t in rest):
            return False
        return not any(not t.startswith("-") for t in rest)
    if sub == "tag":
        # A positional IS the new tag name (a write); flags/filters are reads.
        if any(t in _BRANCH_WRITE for t in rest):
            return False
        return not any(not t.startswith("-") for t in rest)
    if sub == "notes":
        # A positional IS the write verb (`add`/`remove`/`prune`); `list`/`show`
        # and flag-only forms (`--ref=X list`) are reads.
        return not any(not t.startswith("-")
                       and t.lower() not in ("list", "show") for t in rest)
    if sub == "worktree":
        # Same: `add`/`remove`/`move`/`lock`/`unlock`/`repair`/`prune` write.
        return not any(not t.startswith("-")
                       and t.lower() not in ("list",) for t in rest)
    if sub == "stash":
        # Bare `git stash` pushes (a write); `list`/`show` read.
        if not rest:
            return False
        return not any(not t.startswith("-")
                       and t.lower() not in ("list", "show") for t in rest)
    return False


def _sanctioned_door(s, seg):
    """The exact `evolve` tool that replaces a blocked hand-run operation.

    2026-12-28 (J26.1): the generic \"isolate it in a linked worktree\" text
    never named the door, so agents guessed wrong tools for many turns.
    Returns (tool, what-it-does) or None when no single door fits.
    """
    rest = _rest_after(seg, s)
    if s == "worktree":
        verbs = [t.lower() for t in rest if not t.startswith("-")]
        if verbs and verbs[0] == "add":
            return ("evolve.create", "create the experiment worktree")
        if verbs and verbs[0] in ("remove", "prune"):
            return ("evolve.abandon",
                    "remove the experiment worktree and branch")
    if s == "branch":
        def _is_delete(t):
            if t in ("-d", "-D", "--delete") or t.startswith("--delete="):
                return True
            # combined short flags: `-df`, `-fd` delete too
            return (t.startswith("-") and not t.startswith("--")
                    and any(c in t[1:] for c in "dD"))
        if any(_is_delete(t) for t in rest):
            return ("evolve.abandon",
                    "remove the experiment worktree and branch")
        # rename/copy/set-upstream/edit-description have no single evolve door
        if any(t in _BRANCH_WRITE or t.startswith("--set-upstream")
               for t in rest):
            return None
        if any(not t.startswith("-") for t in rest):
            return ("evolve.create", "create the experiment worktree")
    return None


def _decide_op(target, sub, seg, main, linked):
    s = (sub or "").lower()
    if not s:
        return 0
    if target == _UNRESOLVED and s in _WRITE_SUBS and s != "push":
        # (`git push` owns an unconditional rule below: it never depends on which
        # checkout the invocation names, so an unreadable target must not mask it.)
        # 2027-01-01 (J19.1): fail CLOSED on a target the guard cannot read, and say
        # WHY. The old text named `git -C <worktree> …` as the sanctioned door while
        # refusing that very form, sending the agent back into the same wall.
        return _block("`git %s` targets a checkout the guard cannot resolve statically "
                      "(the `-C`/`--work-tree` value is built at run time — a shell "
                      "variable or a command substitution) — refused. Spell the "
                      "worktree path literally, or run it from inside the worktree "
                      "(`cd <linked worktree> && git %s …`), or use the `evolve` tool. "
                      "See the gitevolve skill." % (s, s))
    if s == "push":
        # never push to main/master/Experimental-Refactor from an agent (any
        # refspec / --all to those) — the integration branch is written by the
        # `evolve` tool alone. `--all`/`--mirror`/`--tags` sweep the protected
        # branches along, and `HEAD` IS the current branch (possibly the trunk),
        # so both are blocked even when no protected NAME is spelled out.
        tail = seg.split("push", 1)[1] if "push" in seg else ""
        if re.search(r"\b(main|master|Experimental-Refactor)\b", tail):
            return _block("pushing to main/master/Experimental-Refactor is forbidden — "
                          "experiments stay LOCAL or on a private fork "
                          "(see the gitevolve skill).")
        if (re.search(r"(^|\s)--(all|mirror|tags)\b", tail)
                or re.search(r"\bHEAD\b", tail)):
            return _block("`git push --all/--mirror/--tags/HEAD` is forbidden — it "
                          "sweeps the protected trunk along (see the gitevolve skill).")
        return 0
    if s in ("branch", "tag", "notes", "worktree", "stash"):
        # ref-minting subcommands double as readers (`branch`, `tag -l`,
        # `worktree list`, `stash list/show`): reads pass, writes never do.
        if _is_linked(target, main, linked):
            return 0  # a linked worktree is the owner's to change
        if _shell_read_only(s, seg):
            return 0
        if s == "stash":
            return _block("`git stash` (beyond list/show) on the SHARED checkout is "
                          "forbidden — stash inside a linked worktree "
                          "(`git -C <worktree> …`). See the gitevolve skill.")
        door = _sanctioned_door(s, seg)
        if door:
            return _block("`git %s` mints/moves a ref on the SHARED checkout — isolate it "
                          "in a linked worktree (`git -C <worktree> …`); the sanctioned "
                          "door is `%s` (%s). See the gitevolve skill."
                          % (s, door[0], door[1]))
        return _block("`git %s` mints/moves a ref on the SHARED checkout — isolate it "
                      "in a linked worktree (`git -C <worktree> …`). "
                      "See the gitevolve skill." % s)
    if s in DANGEROUS_SUB:
        if _is_linked(target, main, linked):
            return 0  # a linked worktree is the owner's to change
        if s == "merge" and _rest_after(seg, "merge") == ["--abort"] \
                and _merge_head_exists(target or main) \
                and _on_merge_branch(target or main):
            # Sanctioned exit from a PAUSED integration merge: evolve.merge can
            # leave MERGE_HEAD on the shared checkout when a later gate refuses.
            # Bare `--abort` (no branch/refspec) only undoes that paused merge
            # back to its pre-merge state — it mints no ref and lands no work.
            # Tightened to the CONFIGURED merge branch (evo.merge_branch /
            # LONGRUN_EVO_MERGE): a paused merge on any other branch of the
            # shared checkout stays blocked. No MERGE_HEAD = nothing paused =
            # still blocked below. NOTE: this hook cannot apply abort_op's
            # ancestor check (MERGE_HEAD ancestor of evo/<name>) — a shell
            # abort carries no experiment name; the ancestor-checked path is
            # the `evolve` tool (`evolve.abort`).
            return 0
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
    if verb == "tag_create" and _truthy(args.get("force")):
        # moving a tag by force rewrites SHARED history (evo/base-* save points
        # live in the same namespace) — never by hand, from any checkout.
        return _block("moving a tag by force (`git.tag_create` + force) is forbidden "
                      "everywhere — tags are minted once, never moved by hand. "
                      "See the gitevolve skill.")
    if verb in TRUNK_BLOCKED_VERBS:
        if target != main and target in linked:
            return 0
        door = {"worktree_add": ("evolve.create", "create the experiment worktree"),
                "branch_create": ("evolve.create", "create the experiment worktree")}.get(verb)
        if door:
            return _block("`git.%s` on the SHARED checkout is forbidden — isolate in a linked "
                          "worktree; the sanctioned door is `%s` (%s). "
                          "See the gitevolve skill." % (verb, door[0], door[1]))
        return _block("`git.%s` on the SHARED checkout is forbidden — isolate in a linked "
                      "worktree or use the `evolve` tool. See the gitevolve skill." % verb)
    if verb in DESTRUCTIVE_VERBS:
        if target != main and target in linked:
            return 0
        door = {"worktree_remove": ("evolve.abandon", "remove the experiment worktree and branch"),
                "branch_delete": ("evolve.abandon", "remove the experiment worktree and branch")}.get(verb)
        if door:
            return _block("`git.%s` on the SHARED checkout is forbidden — isolate in a linked "
                          "worktree; the sanctioned door is `%s` (%s). "
                          "See the gitevolve skill." % (verb, door[0], door[1]))
        return _block("`git.%s` on the SHARED checkout is forbidden — isolate in a linked "
                      "worktree or use the `evolve` tool. See the gitevolve skill." % verb)
    return 0


def _guard_shell(args, main, linked, here):
    cmd = str(args.get("command") or "")
    code = 0
    for target, sub, seg in _git_ops(cmd, base=args.get("repo") or args.get("cwd") or here):
        code = _decide_op(target or here, sub, seg, main, linked) or code
    return code


def _python_command_strings(code):
    """Shell-command strings a python snippet hands to a process spawner.

    `python.run` never shows the guard a command line — the git invocation
    hides inside the CODE (`subprocess.run("git commit …")`, `os.system(…)`,
    the list form `["git", "commit", …]`). The candidates are the string
    arguments of spawn calls ONLY: a string that is DATA (a print, a comment,
    a docstring that merely mentions `git merge`) is not a call — the same
    distinction `_git_ops` draws for shell text (J169.1). Unparsable code
    yields no candidates: the snippet fails on its own at run time, and the
    guard fail-opens on what it cannot read, like an unparsable payload.
    """
    import ast
    try:
        tree = ast.parse(code or "")
    except SyntaxError:
        return []
    _SPAWN = {"run", "call", "check_call", "check_output", "Popen",
              "system", "popen", "spawnl", "spawnlp", "spawnle",
              "spawnv", "spawnvp", "spawnve", "execv", "execvp", "execl",
              "execlp", "execle"}
    out = []

    def _const(node):
        try:
            return ast.literal_eval(node)
        except Exception:  # noqa: BLE001 — not a literal: not a candidate
            return None

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        name = fn.attr if isinstance(fn, ast.Attribute) else (
            fn.id if isinstance(fn, ast.Name) else "")
        if name not in _SPAWN:
            continue
        for arg in list(node.args) + [kw.value for kw in node.keywords]:
            v = _const(arg)
            if isinstance(v, str):
                out.append(v)
            elif (isinstance(v, (list, tuple)) and v
                    and all(isinstance(x, str) for x in v)):
                out.append(" ".join(v))
    return out


def _guard_python(args, main, linked, here):
    """`python.run` judged by the SAME policy as a shell command (1352).

    The hook matcher covered only `git|shell`, so the identical git write the
    guard refused in `shell.exec` sailed through inside a python snippet and
    the guard was advisory, not a boundary. The snippet's implicit target is
    its `workspace` arg (the chat loop injects the session workspace, exactly
    like shell), else the caller's own cwd — the same base `_guard_shell`
    uses. Static reach, stated plainly: a command BUILT at run time
    (variables, f-strings, `bash -c` wrapping) is as invisible here as it is
    inside a shell string — the policy is uniform, not omniscient. An
    internal error in this NEW extraction layer fail-opens (returns 0): the
    recognised-op path below is the shared, battle-tested one, and a bug in
    the scanner must not take every `python.run` call down with it.
    """
    try:
        base = args.get("workspace") or args.get("repo") or args.get("cwd") or here
        code = 0
        for text in _python_command_strings(str(args.get("code") or "")):
            for target, sub, seg in _git_ops(text, base=base):
                code = _decide_op(target or _norm(base), sub, seg,
                                  main, linked) or code
        return code
    except Exception:  # noqa: BLE001 — scanner bug: fail-open, never a crash
        return 0


def main():
    tool = (os.environ.get("LONGRUN_TOOL") or "").strip()
    base = tool.split(".", 1)[0]
    if base not in ("git", "shell", "python"):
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
    if base == "python":
        return _guard_python(args, main_root, linked, here)
    return _guard_shell(args, main_root, linked, here)


if __name__ == "__main__":
    sys.exit(main())
