---
name: gitevolve
description: "The ONE git + evolve workflow for ANY codebase (default) and the harness itself (`self:true`). Detect-first isolated worktrees (never nest, submodule guard); placed + ignored worktree dirs; sandbox fallback; setup + clean baseline; audited `--no-ff` vs REBASE-exception (+`merged/<name>`); HARMONISE conflicts; `git.*`/`evolve.*` map; ALIVE/DIRTY/DETACHED worktrees; a DIRTY trunk is NEVER rebased/cleaned (isolate from the committed HEAD); no uncommitted worktree left behind; notes; product-only commits; sweep; authorised to STOP a run-away session. Triggers: gitevolve, git, worktree, branch, merge, rebase, conflict, harmonise, unmerged, dirty main, dirty trunk, uncommitted worktree, stop session, note, commit, cleanup, prune."
origin: longrun
always: true
---

# Gitevolve — one git/evolve workflow (any codebase + the harness)

`evolve` changes a git codebase in an isolated worktree, proves it, merges it back. Default = ACTIVE WORKSPACE repo; `repo:<path>` = ANY checkout; `evolve{self:true}` = the harness (rules at bottom). SINGLE source — prompt, `architect.md`, tool descriptions POINT here; never hand-run `git worktree`.

## Git workflow — one writer, audited merges

- **ONE writer per checkout.** The shared checkout is READ-ONLY for agents: DIRTY tree you did not make = another writer — WAIT, ISOLATE in a linked worktree, or ASK; never `stash`/`clean`/overwrite. **A DIRTY trunk (`main`/`master`/the integration branch) is NEVER yours to clean or rebase**: `rebase`/`stash`/`clean`/`reset --hard`/`checkout --` on it rewrite or hide the other writer's work (the guard blocks them, exit 2). The recovery is to ISOLATE from the COMMITTED base, which is always clean — `git worktree add <path> -b <branch> HEAD` (or `origin/<branch>`); the dirty files stay with their owner and are NOT carried into your worktree. Never "clean the trunk to get a base", never rebase the trunk to make it match — isolate, always. Worktree: `git worktree add ~/.config/superpowers/worktrees/<project>/<branch> -b <branch> <base>`. Hook `scripts/hooks/guard_git.py` (exit 2) blocks commit/add/reset/checkout/switch/clean/stash on the shared checkout and any push to main/master — run `git -C <worktree> …` or `evolve`.
- **Detect first — never nest.** Before creating anything, compare `GIT_DIR=$(cd "$(git rev-parse --git-dir)" 2>/dev/null && pwd -P)` with `GIT_COMMON=$(cd "$(git rev-parse --git-common-dir)" 2>/dev/null && pwd -P)`: equal = normal checkout (create one worktree); different = already inside a linked worktree (work there, do NOT nest another). Submodule guard: a non-empty `git rev-parse --show-superproject-working-tree` means a submodule, not isolation — treat as a normal checkout. (Superpowers `using-git-worktrees` Step 0, digested here so the procedure runs without it installed.)
- **Where the worktree lives.** Explicit operator preference wins. Otherwise: existing project-local `.worktrees/` (preferred) or `worktrees/`, then the existing global `~/.config/superpowers/worktrees/<project>/` (backward compat — this harness's default), else `.worktrees/` at the project root. A project-local directory MUST be ignored before the first worktree (`git check-ignore -q .worktrees` — if empty, add it to `.gitignore` and commit that first); a global directory needs no verification. Never let worktree contents pollute another checkout's `git status`.
- **Sandbox fallback.** If `git worktree add` fails with a permission/sandbox denial, say so and work in the current directory instead — then run setup and the baseline suite in place before touching code.
- **Setup + clean baseline inside the worktree.** Auto-detect and run it (`package.json` → `npm install`; `Cargo.toml` → `cargo build`; `requirements.txt`/`pyproject.toml` → `pip install`; `go.mod` → `go mod download`), then run the project suite once. Green = `Worktree ready at <path>` and implement. Red = stop, report the failures, and ask/escalate — a red baseline means later failures cannot be attributed to the change.
- **Integrate ONE branch at a time** with an AUDITED `evolve{action:'merge', name:<n>}` — the tool is the ONLY writer of the integration checkout, and it lands `--no-ff` for you. Re-read `git -C <main> rev-parse --abbrev-ref HEAD` before merging. A hand-run `git merge` on the shared checkout is REFUSED by `scripts/hooks/guard_git.py` (exit 126) BY DESIGN — never try it, and never work around it.
- **REBASE is the EXCEPTION** (PRIVATE branch only): hides the branch, so MUST tag `merged/<name>`. Never rebase `Experimental-Refactor`/`master`.
- **HARMONISE any conflict**: both intents + common ancestor; no marker, no dropped side; prove with tests; escalate contract/migration/permission changes.
- **Close a merged branch**: `git worktree remove <path>` + `git branch -d <branch>` (`-d`, never `-D`; never a non-empty tree).

## The loop

status → `create{name}` (`evo/<name>`; edit only inside) → test INSIDE → `commit{name, summary, changes, why}` (`evo(<name>): …`; other tips refused) → `review` → `merge` (or `abandon`). SELF source change with NO test change refused at merge.

## Commit your own work + TURN-END gate

`merge` takes ONLY committed work. **A delegation is not delivery until its COMMIT is in the trunk** (`git merge-base --is-ancestor <sha> <target>`). **A turn that OWNS a worktree must not END DIRTY**: commit, or `git.note_add` what remains + flag it — silent dirty tree at turn end is a DEFECT.

**No uncommitted worktree left behind — enumerate at START and END.** `git.worktrees` lists every tree with `dirty` + `alive`: a `dirty:true` tree with a LIVE owner (`alive:true`) is work in progress — hands off; a `dirty:true` tree with NO live owner is RETRIEVABLE work — `salvage` (+ `note_add` why) BEFORE any prune, never prune/ignore it. State the dirty-tree count you found vs the count at end; a tree that was dirty at START and still dirty at END with no note is a defect you left behind.

## Tool map

- `evolve`: status · prepare · create · list · diff · commit · review · overlaps · plan · rebase (resolve:true leaves OPEN; tags `merged/<name>`) · continue · abort · merge (`--no-ff`) · abandon · rollback · failure/ack-failure.
- `git`: run · status · log · diff · compare · branches · tags · worktrees · unmerged (added/missing) · conflicts · notes · note_add · salvage (commit dead WIP + NOTE; `include_untracked:false`) · review · branch_create/delete/rename/switch · worktree_add/remove/prune/lock/unlock · sweep (`dry_run`) · tag_create/delete/push · fork · cherry_pick/revert/reset (writes ask approval).

## Who merges — VALUABLE · ALIGNED · NOT SUPERSEDED

You (or Architect/lead as integrator of last resort) merge; operator owns `master`/`main`. `overlaps` then `plan` before multi-merge. ALIGNED = the trial replay of the branch onto the target is CLEAN (prove it with `git merge-tree` or `evolve{action:'review'}`, never by rebasing to test). NOT SUPERSEDED = read diff; target already does it → DROP your hunk. Red suite fixed on branch, never by weakening pin. Syntax-gate: `py_compile` / `node --check`. The ONE way to land a branch is `evolve{action:'merge', name:<n>}`; `git merge-base --is-ancestor <sha> <base>` is the READ-ONLY proof it landed.

## Worktree state — ALIVE / DIRTY / DETACHED

`git.worktrees` → owner, `agent_id`, lifecycle, `owner_source`, alive (live turn authoritative; null = unknown), orphan, dirty, ahead/behind, age, warnings. Ownership from OWNER REGISTRY (`data/worktree_owners.json`), then records, then path — DATA, never guess. alive:true = hands off. alive:false/orphan:true = ADOPT only if complete (complete → commit + note, `merge --no-ff`; half-done → escalate). alive:null = fix a COPY in your worktree. Dirty tree, no live owner → salvage/review, never prune/ignore. Merged branch + DIRTY tree is NOT dead (`ahead:0` + dirty = waiting to commit). DETACHED = no ref: tag/branch (`evo/restore-*`) BEFORE removal. Branch ref is NOT state — enumerate WORKTREES.

## UNMERGED = ancestry, not content

Rebase/cherry-pick lands SAME change under NEW commits → reads "unmerged" while content is in trunk. Prove with `cherry -v <target> <branch>` (`-` = applied) — never re-merge. `git.unmerged` COUNTS: `missing == 0` = superseded (land nothing); non-zero `missing` = lines base lacks. Shelved unique content keeps `evo/restore-*` first.

## Concurrent same-file worktrees — order + no-loss

Two branches editing the SAME file do NOT merge in any order: order is decided, never indifferent.

- **Find the competitor first.** Before merging, enumerate worktrees (`git.worktrees`: owner, alive, dirty, age) AND unmerged branches touching your files (`git log <base>..<other> -- <file>` per ref). A branch with zero unmerged commits can still hold uncommitted edits — judge the working tree, never the ref alone.
- **Land the behaviour change first, the wording second.** A branch that changes what the code DOES (or what a prompt MEANS) lands before a branch that only rewords the same region. The second branch then rebases/re-applies its wording ON TOP and re-proves the battery. The reduced/halved text wins over the original when its pins stay green — the green suite IS the proof nothing was lost — and the wording-only hunk is re-applied after it, never instead of it.
- **Same lines = safe stop, different lines = suspect.** Edits to the SAME lines conflict and git STOPS you — harmonise both intents via the common ancestor, drop nothing silently. Edits to DIFFERENT lines of the same file merge CLEAN and that is exactly where loss hides: the merge can keep both texts while one claim dies (a replaced block, a pointer that no longer points). After every clean same-file merge, audit each side's claims in the merged tree: grep every changed symbol/endpoint/phrase in its new home and run both branches' pins. "Battery green" alone is not the audit when a pin was retargeted instead of ported.
- **Never pick a side blind.** A conflict resolved by taking one whole side is data loss, not a resolution. Overlapping hunks keep the behaviour change and re-apply the wording part on top; say in the commit which hunk was kept, which re-applied, which dropped as superseded and why.

## Notes — shared decision or lost

Notes live in `refs/notes/longrun` (no rewrite, shared). `git.notes` / `{target}` reads (read BEFORE touching a branch); `git.note_add` writes (never silent overwrite; `replace` to overwrite). A decision another agent would re-derive is INCOMPLETE until a note — silent decision is a defect; an unmerged branch without a `git.note_add` reason is a defect.

## Battery vs live service

Battery needs NO restart (imports from disk); restart is for LIVE service only, via durable `harness.restart` (DEFERS while another turn in flight — never kill a teammate's turn).

## Breaking a loop — STOPPING a run-away session (authorised)

A turn that LOOPS — repeating the same call/arg, re-deriving what a note already answers, or fighting the same dirty checkout for minutes — costs more than it can deliver. When a provably-stuck/looping session blocks a correct result you ARE authorised to stop it: abort its run (`POST /api/agent/control {runId, action:'abort'}` / `POST /api/chat/abort`, naming the session; `control abort` on the CLI), when reachable. Order: (1) leave it alone; (2) fix a COPY in YOUR worktree, never mutate theirs; (3) `harness.restart` — ALLOWED and safe, it DEFERS an in-flight turn and never kills it; (4) LAST RESORT the abort above, only for a PROVEN loop. Never kill a healthy teammate turn (AGENTS.md): say why, name the session, and leave a `git.note_add` so the reason outlives the run.

## Conflicts

Detect FIRST: `git.conflicts` (`in_progress`, `op`, `unmerged` files, one-line `summary`). Merge TARGET INTO branch and harmonise, land `--no-ff`. Rebase exception: `rebase{resolve:true}` (OPEN, files named) → reconcile BOTH sides (no marker) → `continue` (refuses on markers) → test → review → merge; `abort` restores.

## Parallel rules

One capability per branch, SMALL; UNIQUE `name` per caller; merge early, sequentially. **One task = ONE experiment** (reuse `evo/<task>` tree, merge delta — never duplicate). New test id = CONTENT-hash: `python3 scripts/new_test.py "<what>"` → `<12hex>_<slug>.py`; never sequential.

## Commit only what the PRODUCT ships

Every path must be NEEDED to build/run/test. Scratch (`*.patch_*.py`), generated output, logs, caches, backups, junk: never commit/push. Stage one by one (`git add <path>`), never `git add -A`; `git show --stat --oneline` before committing. Stray committed file: `git rm --cached <path>` (it stays on disk) + a `.gitignore` rule so it cannot come back.

## WebUI proof

Never force `location.reload()`. `browser` is text-only — Chrome DevTools MCP or `not verified`.

## The harness itself (`self:true`)

Generic rules apply anywhere; `self:true` adds: target `src/longrun/**`,`webui/**`, gated by `approvals.allow_nucleous_write`; merge branch `Experimental-Refactor`, `master` = operator-only BACKUP. No test change on SELF source change = refused at merge; code stays OLD until `harness{action:"restart"}` (defers in-flight turns). `watchdog.py` HARD-LOCKED. `merge` keeps branch: then `abandon` (never abandon UNMERGED).

## Housekeeping — sweep

**EVERY agent runs `git.sweep` at START and END** (`dry_run:true` previews). TWO prunes, NOT the same: **`git.sweep`** removes CLEAN+MERGED trees and their branches; **`git.worktree_prune`** drops METADATA of gone dirs only. `git.sweep` PRUNES only CLEAN+MERGED — never main checkout, DIRTY, LIVE owner, LOCKED, UNMERGED, or a DETACHED tree with a live owner; a clean MERGED tip is pruned even when its session has a turn in flight elsewhere (`alive` names the session, not the tree; removal records `was_alive`). `git.worktrees` also reports `phantom-dir` folders git never listed (dead leftovers; advisory — inspect, then remove or move by hand, never `rm -rf` an unverified tree). By hand, one tree at a time: dirty+dead → `salvage` + note; half-done → escalate; locked → unlock; detached → tag first; phantom (dir gone) → prune (metadata only; if MOVED, `git.run → worktree repair`). `remove` refuses on edits/untracked/lock/submodule — a SIGNAL; `--force` deletes uncommitted changes forever; NEVER `rm -rf`; removing a tree never deletes its branch.

## Boundaries

`master`/`main` operator-only; never push shared `origin` (experiments LOCAL). Never delete UNMERGED branch (`-d`, never `-D`); never remove non-empty worktree; never leave a branch unmerged without a `git.note_add` reason.

**`git filter-repo` deletes `origin` BY DESIGN** (a history rewrite must never push by accident): an empty `git remote -v` after a rewrite is EXPECTED, not a lost repo. Re-attach before any sync — `git remote add origin <url>` + `git fetch --prune`, then re-set the branch upstreams — and never "fix" it by re-cloning over a live checkout. Prove the remote exists BEFORE claiming a branch is unpublished: `git ls-remote <url>` against the remote, never the local config alone.
