---
name: gitevolve
description: "The ONE git + evolve workflow for ANY workspace codebase (default) and for the harness itself (`self:true`). Isolated worktrees; commit-your-own-work + turn-end gate; who merges; audited `--no-ff` vs REBASE-exception (+`merged/<name>`); conflict HARMONISATION; the `git.*`/`evolve.*` tool map; ALIVE/STOPPED/DIRTY/DETACHED worktrees; notes; product-only commits; and the housekeeping sweep (remove/prune/unlock, --force = loss, detached = tag). Read before any change to a repo or branch. Triggers: gitevolve, git, worktree, branch, merge, rebase, conflict, harmonise, unmerged, who worked, note, commit, push, cleanup, prune. IT: git, branch, merge, rebase, worktree, conflitto, nota, commit, pulizia."
origin: longrun
always: true
---

# Gitevolve — one git/evolve workflow (any codebase + the harness)

`evolve` changes a git codebase in an isolated worktree, proves it, merges it back. Default target = the ACTIVE WORKSPACE repo; `repo:<path>` = ANY checkout; `evolve{self:true}` = the harness (its own rules, bottom). This is the SINGLE source: the built-in prompt, `architect.md` and the tool descriptions POINT here — never hand-run `git worktree`.

## Git workflow — one writer, audited merges

- **ONE writer per checkout.** The shared checkout is READ-ONLY for agents: if the shared tree is DIRTY and not from you, another writer owns it — WAIT, ISOLATE in a linked worktree, or ASK; never `stash`/`clean`/overwrite. Worktree: `git worktree add ~/.config/superpowers/worktrees/<project>/<branch> -b <branch> $(git -C <main> rev-parse Experimental-Refactor)`. ENFORCED by a hook (`scripts/hooks/guard_git.py`, exit 2) blocking commit/add/reset/checkout/switch/clean/stash on the shared checkout and any push to main/master — run `git -C <worktree> …` or `evolve` instead.
- **Integrate ONE branch at a time** with an AUDITED `merge --no-ff <branch>` from the main path (records when/from-where/which branch). Re-read `git -C <main> rev-parse --abbrev-ref HEAD` before merging; after, HEAD = `origin/Experimental-Refactor`.
- **REBASE is the EXCEPTION** (PRIVATE branch only): it hides the branch, so it MUST tag `merged/<name>` (`evolve{action:'rebase'}` does it; a manual `git rebase` must). Never rebase `Experimental-Refactor`/`master`.
- **HARMONISE any conflict**: both intents + the common ancestor; no marker, no dropped side; prove with tests; escalate a contract/migration/permission change.
- **Close a merged branch**: `git worktree remove <path>` + `git branch -d <branch>` (`-d`, never `-D`; never a non-empty tree).

## The loop

status → `create{name}` (worktree on `evo/<name>`; edit only inside) → test INSIDE → `commit{name, summary, changes, why}` (`evo(<name>): …`; any other tip is refused) → `review` → `merge` (or `abandon`). A SELF source change with NO test change is refused at merge.

## Commit your own work + TURN-END gate

`merge` takes ONLY committed work; uncommitted edits show in no ref. **A delegation is not delivery until its COMMIT is in the trunk**: check `git merge-base --is-ancestor <sha> <target>`. **A turn that OWNS a worktree must not END with it DIRTY**: commit the delta, or write a `git.note_add` of what remains and flag it — a silent dirty worktree at turn's end is a DEFECT.

## Tool map

- `evolve`: status · prepare (restore tag) · create · list · diff · commit · review · overlaps · plan · rebase (resolve:true leaves it OPEN; tags `merged/<name>`) · continue · abort · merge (audited `--no-ff`) · abandon · rollback · failure/ack-failure.
- `git`: run (raw CLI) · status · log · diff · compare · branches · tags · worktrees · unmerged (added/missing) · conflicts · notes · note_add · salvage (commit a dead session's WIP + NOTE for review) · review · branch_create/delete/rename/switch · worktree_add/remove/prune/lock/unlock · sweep (`dry_run` previews) · tag_create/delete/push · fork · cherry_pick/revert/reset (writes ask approval).

## Who merges — VALUABLE · ALIGNED · NOT SUPERSEDED

You (or the Architect/lead as integrator of last resort) merge; the operator owns `master`/`main`. `overlaps` then `plan` before merging several. ALIGNED = a trial `git merge --no-commit --no-ff` replays clean (then `--abort`; do NOT rebase to test). NOT SUPERSEDED = read the diff; the target already does it → DROP your hunk (a duplicate is a second truth). A red suite is fixed on the branch, never by weakening a pin. Syntax-gate: `py_compile` / `node --check`.

## Worktree state — ALIVE / STOPPED / DIRTY / DETACHED

`git.worktrees` → owner, `agent_id` (`A<n>`), lifecycle (who created/worked/committed/merged it) + `owner_source` (`registry`/`recovered`/`path`/`none`), alive (a live turn is authoritative; null = unknown), orphan (dead owner left work), dirty count, ahead/behind, age, warnings (`scratch-tree`/`orphan-wip`/`unowned-wip` — the Source panel list). Ownership comes from the OWNER REGISTRY (`data/worktree_owners.json`), then the durable records, then the path — DATA, never a guess. alive:true = hands off. alive:false/orphan:true = ADOPT only if complete (read the diff first: complete → commit + note, integrate on its own branch with `merge --no-ff`; half-done → escalate with it). alive:null = fix a COPY in your worktree. A dirty tree with no live/known owner is salvaged/reviewed, never pruned or ignored (`git.salvage` commits the WIP on its OWN branch + a NOTE for a DIFFERENT reviewer; `include_untracked:false`, a clean tree is refused). A merged branch with a DIRTY worktree is NOT dead: commit the delta and merge it (`ahead:0` + dirty = waiting to be committed). DETACHED = no ref: tag/branch it (`evo/restore-*`) BEFORE removal. A branch ref is NOT the state — enumerate the WORKTREES.

## UNMERGED = ancestry, not content

A rebase/cherry-pick lands the SAME change under NEW commits, so the branch reads "unmerged" while its content is in the trunk. Prove with `git run → cherry -v <target> <branch>` (`-` = applied) — never re-merge. Read `git.unmerged` COUNTS: `missing == 0` = superseded (land nothing, leave it); non-zero `missing` = added lines the base lacks. Unique content you set aside keeps an `evo/restore-*` tag first.

## Notes — a shared decision, or it is lost

Notes live in `refs/notes/longrun` (attach to an object, no commit rewrite, shared). `git.notes` (no target = all, with branches) / `{target}` reads one; read BEFORE touching a branch. WRITE with `git.note_add` (never a silent overwrite; pass `replace`). A decision another agent would re-derive is INCOMPLETE until it is a note — a silent decision is a defect, and a branch left unmerged without a `git.note_add` reason is a defect.

## Battery vs live service (which restart)

The battery needs NO restart (it imports the modules from disk); a restart is for the LIVE service only. Do it through the durable ticket `harness.restart`, which DEFERS while another session has a turn in flight — never kill a teammate's turn for a deploy.

## Conflicts

Detect FIRST: `git.conflicts` returns `in_progress`, `op`, the `unmerged` files, a one-line `summary` (the same read as the Source panel ALERT and the turn-start notice; a PAUSED tree is never a finished turn — finish it or abort it, and say which). Merge the TARGET INTO the branch and harmonise, then land `--no-ff`. Rebase exception: `rebase{resolve:true}` (left OPEN, files named) → reconcile BOTH sides (no marker) → `continue` (refuses while markers remain) → test → review → merge; `abort` restores.

## Parallel rules

- One capability per branch, SMALL; a UNIQUE `name` per caller. Merge early and sequentially.
- **One task = ONE experiment**: reuse an existing `evo/<task>`/session tree (merge its delta) — never spawn duplicates for the same job.
- A new acceptance test takes a CONTENT-hash id: `python3 scripts/new_test.py "<what>"` mints `<12hex>_<slug>.py`; never a sequential `vNNNN`.

## Commit only what the PRODUCT ships

Ask of every path whether the standard codebase NEEDS it to build, run or be tested. Scratch files (`*.patch_*.py`), generated output, logs, caches, backups and junk must never be committed or pushed, on any branch. Stage paths one by one (`git add <path>`), never `git add -A` / `git add .`; read `git show --stat --oneline` before committing and confirm the list. A stray file already committed: `git rm --cached <path>` (it stays on disk) + a `.gitignore` rule so it cannot come back.

## WebUI proof

Never force `location.reload()`; the build chip reloads deliberately. `browser` is text-only — use Chrome DevTools MCP on the operator's page, or report `not verified`.

## The harness itself (`self:true`)

The generic rules above apply to ANY codebase; `self:true` adds: target = this harness (`src/longrun/**`,`webui/**`), gated by `approvals.allow_nucleous_write`; merge branch `Experimental-Refactor`, `master` is the operator-only BACKUP. No test change on a SELF source change = refused at merge; code stays OLD until `harness{action:"restart"}` (its ticket defers while another turn is in flight, resumes after boot; never force). `watchdog.py` is HARD-LOCKED. `merge` keeps the branch: then `abandon` (base tag stays); never abandon an UNMERGED one.

## Housekeeping — the sweep (no worktree left behind)

**EVERY agent runs `git.sweep` at the START and END of a task** (`dry_run:true` previews). `git.sweep` PRUNES only CLEAN+MERGED worktrees — never the main checkout, a DIRTY tree, a LIVE owner, a LOCKED tree or an UNMERGED branch. `git.worktree_prune` only drops METADATA of an already-gone dir, never a tree. By hand, one tree at a time: dirty+dead → `git.salvage` (commit + note) then review; half-done → escalate; locked → `worktree unlock` first; detached → tag the commit first; phantom (dir gone) → `worktree prune`. `remove` refuses on edits/untracked/lock/submodule — a SIGNAL, never force; `--force` PERMANENTLY deletes uncommitted changes; NEVER `rm -rf` a worktree; removing a worktree never deletes its branch (`-d` separately).

## Boundaries

`master`/`main` operator-only; never push the shared `origin` (experiments stay LOCAL). Never delete an UNMERGED branch (`git branch -d`, never `-D`); never remove a non-empty worktree; never leave a branch unmerged without a `git.note_add` reason.
