---
name: gitevolve
description: "The ONE git + evolve workflow for ANY codebase and the harness (`self:true`). Isolated worktrees (detect-first, never nest, submodule guard); placement + gitignore; sandbox fallback; clean baseline; audited `--no-ff` vs the REBASE exception (+`merged/<name>`); HARMONISE conflicts; `git.*`/`evolve.*` map; ALIVE/DIRTY/DETACHED trees; a DIRTY trunk is never rebased/cleaned; no uncommitted worktree left behind; notes; product-only commits; sweep; stopping a run-away session. Triggers: git, worktree, branch, merge, rebase, conflict, harmonise, unmerged, dirty trunk, uncommitted worktree, note, commit, prune."
origin: longrun
always: true
---

# Gitevolve — one git/evolve workflow

`evolve` changes a git codebase in an isolated worktree, proves it, merges it back. Default = ACTIVE WORKSPACE repo; `repo:<path>` = ANY checkout; `self:true` = the harness. SINGLE source: prompt, `architect.md` and tool descriptions POINT here — never hand-run `git worktree`.

## One writer, audited merges

- **ONE writer per checkout.** The shared checkout is READ-ONLY for agents: a DIRTY tree you did not make is another writer — WAIT, ISOLATE in a linked worktree, or ASK; never `stash`/`clean`/overwrite. A DIRTY trunk is NEVER yours to clean or rebase. Isolate from the always-clean COMMITTED base (`git worktree add ~/.config/superpowers/worktrees/<project>/<branch> -b <branch> <base>`, `<base>` = `HEAD` or `origin/<branch>`); dirty files stay with their owner. `scripts/hooks/guard_git.py` blocks commit/add/reset/checkout/switch/clean/stash there and any push to main/master (exit 2; 126 on a hand-run merge).
- **Detect first, never nest.** `git rev-parse --git-dir` vs `--git-common-dir` (`pwd -P`): equal = normal checkout (create one); different = already linked (work there, do NOT nest). Non-empty `--show-superproject-working-tree` = submodule, treat as normal.
- **Where.** Operator preference wins; else `.worktrees/`/`worktrees/` (gitignored: `git check-ignore -q`), then `~/.config/superpowers/worktrees/<project>/`, else `.worktrees/`.
- **Fallback + baseline.** `worktree add` denied: say so, work in place. Then auto-detect setup (`package.json`→npm install, `Cargo.toml`→cargo build, `requirements.txt`/`pyproject.toml`→pip install, `go.mod`→go mod download) and run the suite once: RED = stop and report — a red baseline makes later failures unattributable.
- **Integrate ONE branch at a time** with `evolve{action:'merge'}` — the ONLY writer of the integration checkout, and it lands `git merge --no-ff` for you. Re-read `git -C <main> rev-parse --abbrev-ref HEAD` first; a hand-run merge on the shared checkout is REFUSED by `scripts/hooks/guard_git.py` BY DESIGN.
- **REBASE is the EXCEPTION** (PRIVATE branch only): it hides the branch, so MUST tag `merged/<name>`. Never rebase `Experimental-Refactor`/`master`.
- **HARMONISE conflicts**: `rebase{name, resolve:true}` leaves the branch OPEN with the files named; reconcile BOTH intents via the common ancestor, then `continue{name}` (refuses on markers) or `abort{name}`. No marker, no dropped side; prove with tests; escalate contract/migration/permission changes.
- **Close a merged branch**: `git worktree remove <path>` + `git branch -d <branch>` (`-d`, never `-D`; never a non-empty tree).

## Loop · turn-end gate · who merges

status → `create{name}` (`evo/<name>`, edit only inside) → test INSIDE → `commit{name, summary, changes, why}` (`evo(<name>): …`; other tips refused) → `review` → `merge` (or `abandon`). SELF source change with NO test change: refused at merge.

`merge` takes ONLY committed work. **A delegation is not delivery until its COMMIT is in the trunk** — prove it with `git merge-base --is-ancestor <sha> <base>` (`<base>` = the checkout's own integration branch, READ it, never assume). A turn owning a worktree must not END DIRTY — commit, or `git.note_add` the remainder; a silent dirty tree is a DEFECT. Report the dirty count at START vs END.

**VALUABLE · ALIGNED · NOT SUPERSEDED.** You (or the Architect as integrator of last resort) merge; the operator owns `master`/`main`. `overlaps`+`plan` before a multi-merge. ALIGNED = the trial replay onto the target is CLEAN (`git merge-tree`/`review`, never rebasing to test). NOT SUPERSEDED = read the diff; target already does it → DROP your hunk. A red suite is fixed on the branch, never by weakening a pin. Syntax-gate `py_compile`/`node --check`.

## Tool map

- `evolve`: status · prepare · create · list · diff · commit · review · overlaps · plan · rebase (resolve:true leaves OPEN, tags `merged/<name>`) · continue · abort · merge · abandon · rollback · failure/ack-failure.
- `git`: run/status/log/diff/compare · branches · tags · worktrees · unmerged · conflicts · notes · note_add · salvage (`include_untracked:false`) · review · branch_create/delete/rename/switch · worktree_add/remove/prune/lock/unlock · sweep (`dry_run`) · tag_create/delete/push · fork · cherry_pick/revert/reset.

## Worktree state · UNMERGED

`git.worktrees` → owner, `agent_id`, `owner_source`, alive (a live turn wins; null = unknown), orphan, dirty, ahead/behind, warnings. Ownership from the OWNER REGISTRY (`data/worktree_owners.json`), then records, then path — DATA, never guess. alive:true = hands off; false/orphan = ADOPT only if complete (commit + note, `merge --no-ff`; half-done → escalate); null = fix a COPY in your tree. Merged branch + DIRTY tree is NOT dead (`ahead:0` + dirty = waiting to commit). DETACHED = no ref: tag/branch (`evo/restore-*`) BEFORE removal. A branch ref is NOT state — enumerate WORKTREES.

**UNMERGED = ancestry, not content**: rebase/cherry-pick lands the SAME change under NEW commits, so prove with `cherry -v <target> <branch>` (`-` = applied), never re-merge; `git.unmerged` `missing == 0` = superseded.

## Concurrent same-file worktrees — order + no-loss

Two branches editing the SAME file do NOT merge in any order: order is decided, never indifferent.

- **Find the competitor first.** Before merging, enumerate worktrees (`git.worktrees`: owner, alive, dirty, age) AND unmerged branches touching your files (`git log <base>..<other> -- <file>` per ref). A branch with zero unmerged commits can still hold uncommitted edits — judge the working tree, never the ref alone.
- **Land the behaviour change first, the wording second.** A branch that changes what the code DOES (or what a prompt MEANS) lands before a branch that only rewords the same region. The second branch then re-applies its wording ON TOP and re-proves the battery. The reduced/halved text wins over the original when its pins stay green — the green suite IS the proof nothing was lost — and the wording-only hunk is re-applied after it, never instead of it.
- **Same lines = safe stop, different lines = suspect.** Edits to the SAME lines conflict and git STOPS you — harmonise both intents via the common ancestor, drop nothing silently. Edits to DIFFERENT lines of the same file merge CLEAN and that is exactly where loss hides: the merge can keep both texts while one claim dies. After every clean same-file merge, audit each side's claims in the merged tree: grep every changed symbol/endpoint/phrase in its new home and run both branches' pins.
- **Never pick a side blind.** A conflict resolved by taking one whole side is data loss, not a resolution. Overlapping hunks keep the behaviour change and re-apply the wording part on top; say in the commit which hunk was kept, which re-applied, which dropped as superseded and why.

## Notes · conflicts · parallel

- **Notes** (`refs/notes/longrun`, no rewrite): read `git.notes` BEFORE touching a branch, `note_add` to write. A decision another agent would re-derive is INCOMPLETE until a note; an unmerged branch without a `git.note_add` reason is a defect.
- **Conflicts**: detect FIRST (`git.conflicts`: `in_progress`, `op`, `unmerged`, `summary`), merge the TARGET INTO the branch, harmonise, land `--no-ff`. Rebase route: `rebase{resolve:true}` (OPEN, files named) → reconcile BOTH sides → `continue` (refuses on markers) → test → review → merge; `abort` restores.
- **Parallel**: one capability per branch, SMALL, UNIQUE `name` per caller, merge early and sequentially. New test id = CONTENT-hash (`scripts/new_test.py "<what>"`), never sequential.

## Product-only commits · WebUI proof

Every path must be NEEDED to build/run/test: scratch (`*.patch_*.py`), generated output, logs, caches, backups must never be committed or pushed, on any branch. Stage one by one (`git add <path>`), never `git add -A`; `git show --stat --oneline` first. Stray committed file: `git rm --cached <path>` (it stays on disk) + a `.gitignore` rule so it cannot come back.

Never force `location.reload()`. `browser` is text-only — Chrome DevTools MCP, or `not verified`.

## The harness itself (`self:true`)

Target `src/longrun/**`,`webui/**`, gated by `approvals.allow_nucleous_write`; merge branch `Experimental-Refactor`, `master` = operator-only BACKUP. No test change on a SELF source change = refused at merge; code stays OLD until `harness{action:"restart"}`. `watchdog.py` HARD-LOCKED. `merge` keeps the branch: then `abandon` (never abandon UNMERGED).

## Sweep · boundaries

EVERY agent runs `git.sweep` at START and END (`dry_run:true` previews). TWO prunes, NOT the same: `git.sweep` removes CLEAN+MERGED trees and branches; `git.worktree_prune` drops the METADATA of gone dirs. Sweep never touches the main checkout, DIRTY, LIVE owner, LOCKED, UNMERGED, or a DETACHED tree with a live owner; a clean MERGED tip IS pruned even when its session has a turn in flight (`alive` = the session, not the tree; `was_alive` recorded). `git.worktrees` reports `phantom-dir` leftovers (advisory — inspect, never `rm -rf` an unverified tree). One tree by hand: dirty+dead → `salvage` + note; half-done → escalate; locked → unlock; detached → tag first; phantom → prune (metadata only; if MOVED, `worktree repair`). `remove` refuses on edits/untracked/lock/submodule — a SIGNAL; `--force` destroys uncommitted changes; removing a tree never deletes its branch.

`master`/`main` operator-only; never push a shared `origin` (experiments LOCAL). Never delete an UNMERGED branch (`-d`, never `-D`); never remove a non-empty worktree; never leave a branch unmerged without a `note_add` reason. `git filter-repo` deletes `origin` BY DESIGN: an empty `git remote -v` afterwards is EXPECTED, not a lost repo — re-attach (`git remote add origin <url>` + `git fetch --prune` + upstreams), never re-clone over a live checkout. Prove the remote exists before claiming a branch unpublished: `git ls-remote <url>`, never local config.

## Battery · breaking a loop

The battery needs NO restart (it imports from disk); restart is for the LIVE service only, via durable `harness.restart` (DEFERS while another turn is in flight — never kill a teammate's turn). A turn that LOOPS (same call/arg, re-deriving what a note answers, fighting one dirty checkout) costs more than it delivers: when a provably-stuck session blocks a correct result you ARE authorised to stop it (`POST /api/agent/control {runId, action:'abort'}` / `POST /api/chat/abort`; `control abort` on the CLI). Order: (1) leave it alone; (2) fix a COPY in YOUR worktree; (3) `harness.restart` — ALLOWED, DEFERS an in-flight turn, never kills it; (4) LAST RESORT the abort, only for a PROVEN loop. Never kill a healthy teammate turn: say why, name the session, leave a `git.note_add`.
