---
name: gitevolve
description: "The ONE git+evolve workflow: isolated worktrees, audited merges, rebase exception, conflict harmonisation, tool map, states, notes, product-only commits, sweep. Triggers: git, worktree, branch, merge, rebase, conflict, commit, prune."
origin: longrun
always: true
---

# Gitevolve — one git/evolve workflow

`evolve`: isolated worktree → prove → merge. Default=ACTIVE WORKSPACE; `repo:<path>`=ANY checkout; `self:true`=harness. SINGLE source: prompt/docs POINT here — never hand-run worktree.

## Worktrees

- **The shared checkout is READ-ONLY for agents — ONE writer per checkout.** DIRTY tree not yours = another writer: WAIT/ISOLATE/ASK; never `stash`/`clean`/overwrite. DIRTY trunk NEVER yours — `restore_trunk`. Isolate from clean COMMITTED base: `git worktree add ~/.config/superpowers/worktrees/<project>/<branch> -b <branch> <base>`; dirty files stay with owner. `guard_git.py` blocks commit/add/reset/checkout/switch/clean/stash + pushes to main/master (exit 2; 126 hand-run merge).
- **Detect first, never nest.** `git rev-parse --git-dir` vs `--git-common-dir` (`pwd -P`): equal = create; different = already linked (work there). Non-empty `--show-superproject-working-tree` = submodule, normal.
- **Where.** Operator preference; else `.worktrees/`/`worktrees/` (gitignored: `git check-ignore -q`), then `~/.config/superpowers/worktrees/<project>/`, else `.worktrees/`.
- **Gitignored paths cannot be delivered via an evolve worktree** — worktree never contains them, `evolve.commit` refuses: `.longrun/rules/` gitignored+NUCLEOUS_PROTECTED (protected≠versioned); use sanctioned door (`rules.save` / `improve.propose(scope=project)`), never "via evolve worktree ONLY".
- **Fallback+baseline.** `worktree add` denied: say so, work in place. Auto-detect setup, run suite once: RED=stop/report.
- **Close merged:** `git worktree remove <path>` + `git branch -d <branch>` (`-d`, never `-D`; never non-empty tree).
- **RETIRE never-mergeable** (`--no-merged`=ANCESTRY): prove (`git cherry -v <target> <branch>` all `-`/recorded rejection) → `git tag -a evo/restore-<slug> <branch> -m "<why>"` → `git branch -D <branch>`. Never `-D` untagged-unmerged/mergeable.

## Loop · gate · who merges

status → `create{name}` (`evo/<name>`, edit only inside) → test INSIDE → `commit{name, summary, changes, why}` (`evo(<name>): <summary>`+`Changes:`+`Why:`) → `review{name}` (BEFORE merge) → `merge{name}` (or `abandon{name}`). SELF source change with NO test change: refused at merge.

**Any branch merges** (`evo/*`/foreign by name); never re-copy worktree. `merge` takes ONLY committed work. **A delegation is not delivery until its COMMIT is in the trunk** — prove `git merge-base --is-ancestor <sha> <base>` (`<base>` via `rev-parse --abbrev-ref HEAD`, never assume). Owning turn must not END DIRTY — commit/`git.note_add`; report dirty START vs END.

**VALUABLE·ALIGNED·NOT SUPERSEDED.** You/Architect merge; operator owns `master`/`main`. `overlaps`+`plan` before multi-merge. ALIGNED=trial replay CLEAN (`merge-tree`/`review`). NOT SUPERSEDED=target does it→DROP. Fix red on branch, never weaken pin. **Integrate ONE branch at a time** — ONLY via `evolve{action:'merge'}`, re-read `rev-parse --abbrev-ref HEAD` first.

**REBASE=EXCEPTION** (PRIVATE only): MUST tag `merged/<name>`; never rebase `Experimental-Refactor`/`master`. **HARMONISE**: `rebase{name,resolve:true}` leaves OPEN; reconcile BOTH intents via ancestor, then `continue{name}`/`abort{name}`. Prove with tests; escalate contract/migration/permission.

<!-- always-end -->

## Tool map

- `evolve`: status · prepare · create · list · diff · commit · review · overlaps · plan · rebase · continue · abort · merge · abandon · rollback · restore_trunk · failure/ack-failure.
- `git`: run/status/log/diff/compare · branches · tags · worktrees · unmerged · conflicts · notes · note_add · salvage (`include_untracked:false`) · review · branch_create/delete/rename/switch · worktree_add/remove/prune/lock/unlock · sweep (`dry_run`) · tag_create/delete/push · fork · cherry_pick/revert/reset.

## State · UNMERGED · notes · parallel

`git.worktrees` → owner, `agent_id`, `owner_source`, alive (live turn wins; null=unknown), orphan, dirty, ahead/behind, warnings. Ownership: OWNER REGISTRY (`worktree_owners.json` in `<data>`), then records, then path — DATA, never guess. alive:true=hands off; false/orphan=ADOPT only if complete (commit+note,`merge --no-ff`; half-done→escalate); null = fix a COPY in your tree. Merged+DIRTY≠dead (`ahead:0` alone≠finished). DETACHED=no ref: tag/branch (`evo/restore-*`) BEFORE removal.

**UNMERGED = ancestry, not content**: rebase/cherry-pick lands SAME change under NEW commits — prove `cherry -v <target> <branch>` (`-`=applied), never re-merge; `git.unmerged` `missing == 0` = superseded.

**Notes** (`refs/notes/longrun`, no rewrite): read `git.notes` BEFORE touching a branch, `note_add` to write. An unmerged branch without a `git.note_add` reason is a defect.

**Parallel**: one capability/branch, SMALL, UNIQUE `name`/caller, merge early+sequentially. New test id = CONTENT-hash (`scripts/new_test.py "<what>"`), never sequential.

## A tree you did not create — commit its work FIRST, then judge

`merge` takes ONLY committed work; uncommitted edits show in NO ref — clean LIST≠clean STATE. Enumerate BOTH `git.worktrees` AND `git worktree list --porcelain`. `alive:false`+work→COMMIT delta on OWN branch FIRST, THEN complete→`merge --no-ff`, half-done→escalate. DETACHED→tag/branch BEFORE `remove`. PHANTOM (`.git`→vanished gitdir)→`git worktree repair`, else PRESERVE+escalate, never `rm -rf`. Stash→recover as COMMIT (`keep/stash-<n>`), never `pop`/`apply`.

## Concurrent same-file worktrees — order + no-loss

Same-file branches do NOT merge in any order.

- **Find competitor first.** `git.worktrees` AND unmerged touching your files (`git log <base>..<other> -- <file>`). Zero commits≠no edits—judge tree, never ref alone.
- **Behaviour first, wording second.** Code/prompt-MEANS change lands first; second re-applies wording ON TOP, re-proves battery. Reduced text wins if pins green.
- **Same lines=safe stop, different lines=suspect.** Same lines conflict, git STOPS—harmonise via ancestor, drop nothing. DIFFERENT lines merge CLEAN—loss hides: both texts survive, one claim dies. After clean merge audit each side's claims (grep symbol in new home), run both pins. `merge{name}`: `merge-tree --write-tree` predicts conflicts; loss-suspect (delete-vs-modify, both remove same line, both ADD same def) REFUSED until tip carries `ACK-DELETE: <path> (reason)` via `git.note_add`; post-merge every branch path in HEAD or RED. Gate4 oracle: pins changed by EITHER side since base run on merged HEAD; red=semantic conflict; none=`no oracle`, never silent pass.
- **Never pick a side blind** (= data loss). Overlapping hunks: keep behaviour, re-apply wording on top; commit says which hunk kept/re-applied/dropped-superseded and why.

## Product-only commits · WebUI proof

**Deliveries are scratch, never root files.** Docs ONLY to `<workspace>/.longrun/scratch/`—never root/tracked. `git status --short` START+END; move/delete untracked root files created; ending untracked=root defect. `fs.write` to shared-checkout root paths is forbidden — deliveries = scratch only; end-of-turn `git status` sweep mandatory before merge/finish. Scratch proven by write-record/read-back, never git status; surface listing `.longrun/scratch` as untracked is bug there (`repogit.status`)—fix there.

**Commit only what PRODUCT ships.** Needed to build/run/test? Scratch (`*.patch_*.py`),generated,logs,caches,backups never committed. Stage singly (`git add <path>`), never `-A`; `git show --stat --oneline` first. Stray: `git rm --cached <path>`+`.gitignore`.

After `webui/**` lands (merge/restart), CALL `webui.reload` (or `harness.reload`) so every tab reloads ITSELF — never leave the operator a "click to reload" chip, never ask F5 (owner: `promoted/webui.publish_reload`). `browser` text-only → PROOF is Chrome DevTools MCP, or `not verified`.

## Harness itself (`self:true`)

Target `src/longrun/**`,`webui/**`, gated `approvals.allow_nucleous_write`; merge `Experimental-Refactor`, `master`=operator BACKUP. No test change on SELF change=refused at merge; OLD until `harness{action:"restart"}`. After restart PROVE (`restart_verify.py` 4/4+`forge.py status` 0) + one live turn SEEN working before prune. Worktree=repair base if boot fails. `merge` keeps branch: then `abandon` (never UNMERGED).

## Sweep · boundaries

EVERY agent runs `git.sweep` START+END (`dry_run:true` previews). `git.sweep`=CLEAN+MERGED trees/branches; `git.worktree_prune`=METADATA of gone dirs. Never main,DIRTY,LIVE,LOCKED,UNMERGED,DETACHED-live; clean MERGED tip pruned even if session in flight (`alive`=session). `phantom-dir`=advisory, inspect, never `rm -rf`.

**Dirty trunk.** `guard_git.py` blocks checkout/restore/stash; `evolve{action:'restore_trunk'}` restores byte-identical, REFUSES UNIQUE edits—commit in worktree/`salvage`. `remove` refuses edits/untracked/lock/submodule=SIGNAL; `--force` destroys uncommitted; tree≠branch.

`master`/`main` operator-only; never push shared `origin` (LOCAL). Never delete UNMERGED mergeable; never remove non-empty; never leave unmerged without `note_add`. `git filter-repo` deletes `origin` BY DESIGN: empty `git remote -v` EXPECTED—re-attach (`remote add`+`fetch --prune`), never re-clone over live. Prove unpublished via `git ls-remote <url>`, never local config.

## Battery · breaking a loop

The battery needs NO restart (imports disk); restart LIVE only via `harness.restart` (DEFERS in-flight, never kill teammate). Provably-stuck session may be stopped (`POST /api/agent/control {runId,action:'abort'}`). Order: (1) leave; (2) fix COPY in YOUR tree; (3) `harness.restart` DEFERS; (4) LAST abort, only PROVEN loop; say why, name session, `git.note_add`.

## Blast radius · cause-first

Live in prompt `## Change discipline`/`## Git workflow`; git-specific: dependent moves SAME commit (code+pin+spec, why), unupdated consumer=defect, unrelated breakage reported not fixed same diff, no land with diagnostic standing.

## Liveness

"Running"=idle window (no OWN event past bound) AND hard ceiling (age≥8×bound); FOREIGN never refreshes. ABORT only FLAGS; leaked mark clears via SWEEP/restart. Restart-replay IDEMPOTENT per interruption or loops. VERIFIED goal must SAY so—vanishing=silent lie.
