#!/usr/bin/env python3
"""Guard block messages name the exact sanctioned evolve tool (J26.1, 2026-12-28).

WHY: `git worktree remove` / `git branch -d` on the shared checkout were
blocked (exit 2 / surfaced as 126) with only "isolate it in a linked
worktree" — never naming the sanctioned door (`evolve.abandon` /
`evolve.create`), costing many turns of wrong-tool guessing. The block
itself is unchanged; only its message must name the door for the
attempted operation.

Run: python3 tests/acceptance/c899ba2aa284_guard_block_messages_name_the_exact_sanctioned_evolve_tool_for_worktree_remove_and_branch_delete.py
"""
import contextlib
import io
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "scripts", "hooks"))
import guard_git  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


MAIN = "/trunk checkout-main"
WT = "/trunk checkout-wt1"
LINKED = {MAIN, WT}
BLOCK, ALLOW = 2, 0


def decide(target, sub, seg):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = guard_git._decide_op(target, sub, seg, MAIN, LINKED)
    return code, buf.getvalue()


def tool(args, verb="run"):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = guard_git._guard_git(args, "git." + verb if "." not in verb else verb,
                                    MAIN, LINKED, MAIN)
    return code, buf.getvalue()


# ---- shell door: worktree remove/prune -> evolve.abandon (still BLOCKED) ----
for seg in ("git worktree remove /tmp/wt-gone",
            "git worktree prune",
            "git worktree remove --force /tmp/wt-gone"):
    code, out = decide(MAIN, "worktree", seg)
    check("shell `%s` BLOCKED and names evolve.abandon" % seg,
          code == BLOCK and "evolve.abandon" in out, (code, out))

# ---- shell door: branch delete -> evolve.abandon (still BLOCKED) ----
for seg in ("git branch -d evo/x", "git branch -D evo/x",
            "git branch --delete evo/x"):
    code, out = decide(MAIN, "branch", seg)
    check("shell `%s` BLOCKED and names evolve.abandon" % seg,
          code == BLOCK and "evolve.abandon" in out, (code, out))

# ---- review hardening: combined delete flags, bare create, rename/copy ----
for seg in ("git branch -df evo/x", "git branch -fd evo/x"):
    code, out = decide(MAIN, "branch", seg)
    check("shell `%s` BLOCKED and names evolve.abandon (not create)" % seg,
          code == BLOCK and "evolve.abandon" in out and "evolve.create" not in out,
          (code, out))
code, out = decide(MAIN, "branch", "git branch evo/newthing")
check("shell `git branch evo/newthing` BLOCKED and names evolve.create",
      code == BLOCK and "evolve.create" in out, (code, out))
for seg in ("git branch -m old new", "git branch -c old new"):
    code, out = decide(MAIN, "branch", seg)
    check("shell `%s` BLOCKED and names no wrong door" % seg,
          code == BLOCK and "evolve.create" not in out and "evolve.abandon" not in out,
          (code, out))

# ---- shell door: worktree add -> evolve.create (still BLOCKED) ----
code, out = decide(MAIN, "worktree", "git worktree add /tmp/wt-new -b evo/new")
check("shell `git worktree add` BLOCKED and names evolve.create",
      code == BLOCK and "evolve.create" in out, (code, out))

# ---- tool door: git.worktree_remove / git.branch_delete -> evolve.abandon ----
for verb, args in [
        ("worktree_remove", {"action": "worktree_remove", "name": "x"}),
        ("branch_delete", {"action": "branch_delete", "name": "evo/x"}),
        ("branch_delete -f", {"action": "branch_delete", "name": "evo/x", "force": True}),
]:
    code, out = tool(args)
    check("tool git.%s BLOCKED and names evolve.abandon" % verb,
          code == BLOCK and "evolve.abandon" in out, (code, out))

# ---- tool door: git.worktree_add -> evolve.create ----
code, out = tool({"action": "worktree_add", "name": "x"})
check("tool git.worktree_add BLOCKED and names evolve.create",
      code == BLOCK and "evolve.create" in out, (code, out))

# ---- block unchanged: reads and linked-worktree writes still ALLOW ----
for sub, seg in [("worktree", "git worktree list --porcelain"),
                 ("branch", "git branch"),
                 ("branch", "git branch -a")]:
    code, out = decide(MAIN, sub, seg)
    check("read `%s` on trunk stays ALLOWED" % seg, code == ALLOW, (code, out))
code, out = decide(WT, "worktree", "git worktree remove /tmp/wt-gone")
check("worktree remove inside a linked worktree stays ALLOWED",
      code == ALLOW, (code, out))
code, out = tool({"action": "branch_delete", "name": "evo/x", "repo": WT})
check("git.branch_delete inside a linked worktree stays ALLOWED",
      code == ALLOW, (code, out))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
