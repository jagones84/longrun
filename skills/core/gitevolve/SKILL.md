---
name: gitevolve
description: "The ONE git + evolve workflow for ANY workspace codebase (default) and for the harness itself (`self:true`). Isolated worktrees; commit-your-own-work + turn-end gate; who merges; audited `--no-ff` vs REBASE-exception (+`merged/<name>`); conflict HARMONISATION; the `git.*`/`evolve.*` tool map; ALIVE/STOPPED/DIRTY/DETACHED worktrees; notes; product-only commits; and the housekeeping sweep (remove/prune/unlock, --force = loss, detached = tag). Read before any change to a repo or branch. Triggers: gitevolve, git, worktree, branch, merge, rebase, conflict, harmonise, unmerged, who worked, note, commit, push, cleanup, prune. IT: git, branch, merge, rebase, worktree, conflitto, nota, commit, pulizia."
origin: longrun
always: true
---

# Gitevolve — one git/evolve workflow (any codebase + the harness)

`evolve` changes a git codebase in an isolated worktree, proves it, merges it back. Default target = the ACTIVE WORKSPACE repo; `repo:<path>` = ANY checkout; `evolve{self:true}` = the harness (its own rules, bottom). This is the SINGLE source: the built-in prompt, `architect.md` and the tool descriptions POINT here — never hand-run `git worktree`.

## Git workflow — one writer, audited merges

- **ONE writer per checkout.** The shared checkout is READ-ONLY for agents: if the shared tree is DIRTY and not from you, another writer owns it — WAIT, ISOLATE in a linked worktree, or ASK; never `stash`/`clean`/overwrite. Worktree: `git worktree add ~/.config/superpowers/worktrees/<project>/<branch> -b <branch> $(git -C <main> rev-parse Experimental-Refactor)`. **This is ENFORCED, not advised**: a PreToolUse hook (`scripts/hooks/guard_git.py`) BLOCKS (exit 2) any `git commit/add/reset/checkout/switch/clean/stash` on the shared checkout and any `push` to main/master — target a linked worktree (`git -C <worktree> …`) or use `evolve`.
- **Integrate ONE branch at a time** with an AUDITED `merge --no-ff <branch>` from the main path (records when/from-where/by-which branch). Re-read `git -C <main> rev-parse --abbrev-ref HEAD` before merging (another writer may have moved the tree); after, HEAD = `origin/Experimental-Refactor`.
- **REBASE is the EXCEPTION** (PRIVATE branch, clearly simpler): it hides the branch, so it MUST tag `merged/<name>` (`evolve{action:'rebase'}` does it; a manual `git rebase` must). Never rebase `Experimental-Refactor`/`master`.
- **HARMONISE any conflict**: both intents + the common ancestor; no marker, no dropped side; prove with tests; escalate a contract/migration/permission change.
- **Close a merged branch**: `git worktree remove <path>` + `git branch -d <branch>` (`-d`, never `-D`; never a non-empty tree).

## The loop

status → `create{name}` (worktree on `evo/<name>`; edit only inside) → test INSIDE → `commit{name, summary, changes, why}` (`evo(<name>): …`; any other tip is refused) → `review` → `merge` (or `abandon`). A SELF source change with NO test change is refused at merge.

## Commit your own work + TURN-END gate

`merge` takes ONLY committed work; uncommitted edits show in NO ref. **A delegation is not delivery until its COMMIT is in the trunk**: check `git merge-base --is-ancestor <sha> <target>`. **A turn that OWNS a worktree must not END with it DIRTY**: commit the delta, or write a `git.note_add` of what remains and flag it — a silent dirty worktree at turn's end is a DEFECT.

## Tool map

- `evolve`: status · prepare (restore tag) · create · list · diff · commit · review · overlaps · plan · rebase (resolve:true leaves it OPEN; tags `merged/<name>`) · continue · abort · merge (audited `--no-ff`) · abandon · rollback · failure/ack-failure.
- `git`: run (raw CLI) · status · log · diff · compare · branches · tags · worktrees · unmerged (added/missing) · conflicts · notes · note_add · salvage (recover a dead session's WIP: commit + note for review) · review · branch_create/delete/rename/switch · worktree_add/remove/prune/lock/unlock · sweep (the housekeeping PRUNE — see §Housekeeping; `dry_run` previews) · tag_create/delete/push · fork · cherry_pick/revert/reset (writes ask approval).

## Who merges — VALUABLE · ALIGNED · NOT SUPERSEDED

You (or the Architect/lead as integrator of last resort) merge; the operator owns `master`/`main`. `overlaps` then `plan` before merging several. ALIGNED = a trial `git merge --no-commit --no-ff` replays clean (then `--abort`; do NOT rebase to test). NOT SUPERSEDED = read the diff; if the target already does it, DROP your hunk (a duplicate is a second truth). A red suite is fixed on the branch, never by weakening a pin. Syntax-gate: `py_compile` / `node --check`.

## Worktree state — ALIVE / STOPPED / DIRTY / DETACHED

`git.worktrees` → owner, `agent_id` (`A<n>`), the ONE `owner_label` the Source panel draws (`A82 · probe-ab · working|idle`, `main checkout` for the primary worktree, `trae · worktree` for an agent tree with NO recoverable owner, `unregistered worktree`, `scratch (detached)` for a branchless tree) + `owner_source` (`registry`/`recovered`/`path`/`none`: recorded at creation / recovered from the durable records / a path guess), `owner_others`, alive (an in-flight turn IS authoritative — the answer holds in ANY process, because an empty in-memory registry falls back to the durable turn record and counts it only while the writer's pid is alive; null = unknown), orphan (dead owner left work), dirty (count), ahead/behind, age, `warn`, and each real branch also carries `lifecycle` — WHO created it, worked in its worktree, committed, and the merge that closed it, plus an ordered `events` timeline (created/worked/committed/merged), built from the durable records only. The report's `warnings` (`scratch-tree`/`orphan-wip`/`unowned-wip`) is the SAME list the Source panel SHOWS and the harness RELAYS at turn start: `scratch-tree` = a dirty DETACHED tree (no branch — a verification/throwaway tree: remove it, do NOT salvage it as somebody's WIP); `orphan-wip` = a dead session's branch work; `unowned-wip` = a branched tree with no registered owner. A dirty tree with no live/known owner must be salvaged/reviewed, never pruned or ignored. The owner comes from the OWNER REGISTRY (`data/worktree_owners.json`), then is RECOVERED from the durable records for a tree the registry never saw, then falls back to the PATH — ownership is read from DATA, not guessed from the folder name. alive:true = hands off. alive:false/orphan:true = ADOPT only if complete (read the diff first), else escalate with it — the WIP is RECOVERED first with `git.salvage {path}`, which COMMITS the uncommitted work on that tree's OWN branch with a recovery message and attaches a NOTE (`reason`: the owner did not commit and may have died before finishing) so a DIFFERENT agent REVIEWS that commit before merge (`include_untracked:false` stages only tracked edits; a clean tree is refused). The RETRIEVING agent writes the note, never the dead one; half-done → escalate with the diff. A repair that is COMPLETE and ALIGNED is integrated on its own branch (`git merge --no-ff`, never `-D`); never discard unread WIP. alive:null = fix a COPY in your worktree. A branch ref is NOT the state — enumerate the WORKTREES. A merged branch with a DIRTY worktree is NOT dead: commit the new edits and merge the delta (`ahead:0` + dirty = work waiting to be committed). DETACHED = the commit is on no ref: tag/branch it (`evo/restore-*`) BEFORE removal (a tag saves commits, not uncommitted files).

## UNMERGED = ancestry, not content

A rebase/cherry-pick lands the SAME change under NEW commits, so the branch reads "unmerged" while its content is in the trunk. Prove with `git.run → cherry -v <target> <branch>` (`-` = applied) — never re-merge. Read `git.unmerged` COUNTS: `missing == 0` = superseded (land nothing, leave it); a non-zero `missing` = added lines the base lacks. Unique content you set aside keeps an `evo/restore-*` tag first.

## Notes — a shared decision, or it is lost

Notes live in `refs/notes/longrun` (attach to an object, no commit rewrite, shared). `git.notes` (no target = all, with branches) / `{target}` reads one; read BEFORE touching a branch. WRITE with `git.note_add` (never a silent overwrite; pass `replace`). A decision another agent would re-derive is INCOMPLETE until it is a note — a silent decision is a defect, and a branch left unmerged without a `git.note_add` reason is a defect.

## Battery vs live service (which restart)

The battery needs NO restart (it imports the modules from disk); a restart is for the LIVE service only. Do it through the durable ticket `harness.restart`, which DEFERS while another session has a turn in flight — never kill a teammate's turn for a deploy.

## Conflicts

Detect it FIRST: `git.conflicts` returns `in_progress`, `op`, the `unmerged` files and a one-line `summary` — the SAME read behind the Source panel's ALERT and the harness turn-start notice (a PAUSED tree is never a finished turn: finish or abort it, and say which). Merge the TARGET INTO the branch and harmonise, then land `--no-ff`. Rebase exception: `rebase{resolve:true}` (left OPEN, files named) → reconcile BOTH sides (no marker) → `continue` (refuses while markers remain) → test → review → merge; `abort` restores.

## Parallel rules

- One capability per branch, SMALL; a UNIQUE `name` per caller. Merge early and sequentially.
- **One task = ONE experiment**: reuse an existing `evo/<task>`/session tree (merge its delta) — spawning a78/a79/a81 for the same job is a DEFECT.
- A new acceptance test takes a CONTENT-hash id: `python3 scripts/new_test.py "<what>"` mints `<12hex>_<slug>.py`; never a sequential `vNNNN`.

## Commit only what the PRODUCT ships

Ask of every path whether the standard codebase NEEDS it to build, run or be tested. Scratch files (`*.patch_*.py`, probes), generated output, local configs, logs, caches, backups and junk must never be committed or pushed, on any branch. Stage paths one by one (`git add <path>`), never `git add -A` / `git add .`; read `git show --stat --oneline` before committing and confirm the list. A stray file already committed: `git rm --cached <path>` (it stays on disk) + a `.gitignore` rule so it cannot come back.

## WebUI proof

Never force `location.reload()`; the build chip reloads deliberately. `browser` is text-only — use Chrome DevTools MCP on the operator's page, or report `not verified`.

## The harness itself (`self:true`)

The generic rules above apply to ANY codebase; `self:true` adds: target = this harness (`src/longrun/**`,`webui/**`), gated by `approvals.allow_nucleous_write`; merge branch `Experimental-Refactor`, `master` is the operator-only BACKUP. No test change on a SELF source change = refused at merge; code stays OLD until `harness{action:"restart"}` (its ticket defers while another turn is in flight, resumes after boot; never force navigation). `watchdog.py` is HARD-LOCKED. `merge` keeps the branch: then `abandon` (base tag stays); never abandon an UNMERGED one.

## Housekeeping — the sweep (no worktree left behind)

**EVERY agent — not only the Architect — runs `git.sweep` at the START and END of a task**: housekeeping is everyone's duty, and it is ONE tool call. TWO different "prunes" exist and they are NOT the same: **`git.sweep`** is the housekeeping one (removes CLEAN+merged worktrees and their branches); **`git.worktree_prune`** (raw `git worktree prune`) only drops METADATA of a directory that is already gone — it never deletes a tree. `git.sweep` PRUNES the CLEAN worktrees whose branch is already MERGED (`worktree remove` + `branch -d`) and NEVER touches the main checkout, a DIRTY tree, a LOCKED tree, an UNMERGED branch, or a DETACHED tree with a live owner; a clean MERGED tip is pruned even when its session still has a turn in flight elsewhere (`alive` names the session, not the tree; the removal records `was_alive`); `dry_run:true` previews. `git.worktrees` also reports `phantom-dir` folders in the worktree root git never listed (dead leftovers; advisory only — inspect, then remove or move by hand, never `rm -rf` a tree you did not verify). Only the EDGE CASES are handled by hand, one tree at a time: dirty+dead→`git.salvage` (commit + note) then another agent reviews, half→escalate; locked→`worktree unlock` first; detached→tag the commit before removal; phantom (dir gone)→`worktree prune` (metadata only; if MOVED, `git.run → worktree repair`). `remove` refuses on edits/untracked/lock/submodule — a SIGNAL, never force; `--force` PERMANENTLY deletes uncommitted changes; NEVER `rm -rf` a worktree; removing a worktree never deletes its branch (`-d` separately).

## Boundaries

`master`/`main` operator-only; never push the shared `origin` (experiments stay LOCAL). Never delete an UNMERGED branch (`git branch -d`, never `-D`); never remove a non-empty worktree; never leave a branch unmerged without a `git.note_add` reason.
