---
name: gitevolve
description: "The ONE git+evolve workflow: isolated worktrees, audited merges, rebase exception, conflict harmonisation, tool map, states, notes, product-only commits, sweep. Triggers: git, worktree, branch, merge, rebase, conflict, commit, prune."
origin: longrun
always: true
---

# Gitevolve — one git/evolve workflow

`evolve`: isolated worktree → prove → merge. Default=ACTIVE WORKSPACE; `repo:<path>`=ANY checkout; `self:true`=harness. SINGLE source: prompt/docs POINT here.

## Worktrees

- **The shared checkout is READ-ONLY for agents — ONE writer per checkout.** A DIRTY tree you did not make is another writer — WAIT, ISOLATE in a linked worktree, or ASK; never `stash`/`clean`/overwrite. DIRTY trunk NEVER yours — `restore_trunk`. Isolate from clean COMMITTED base: `git worktree add ~/.config/superpowers/worktrees/<project>/<branch> -b <branch> <base>`; dirty files stay with owner. `guard_git.py` blocks commit/add/reset/checkout/switch/clean/stash + pushes to main/master.
- **Detect first, never nest.** `git rev-parse --git-dir` vs `--git-common-dir` (`pwd -P`): equal = create; different = already linked. Non-empty `--show-superproject-working-tree` = submodule.
- **Where.** Operator preference; else `.worktrees/`/`worktrees/` (gitignored: `git check-ignore -q`), then `~/.config/superpowers/worktrees/<project>/`.
- **Gitignored paths cannot be delivered via an evolve worktree** — `evolve.commit` refuses them: `.longrun/rules/` gitignored+NUCLEOUS_PROTECTED (protected≠versioned); use sanctioned door (`rules.save` / `improve.propose(scope=project)`).
- **Fallback+baseline.** `worktree add` denied: say so, work in place. Run the suite once: RED=stop.
- **Close merged:** `git worktree remove <path>` + `git branch -d <branch>` (`-d`, never `-D`; never non-empty).
- **RETIRE never-mergeable** (`--no-merged`=ANCESTRY): prove (`git cherry -v <target> <branch>` all `-`/recorded rejection) → `git tag -a evo/restore-<slug> <branch> -m "<why>"` → `git branch -D <branch>`. Never `-D` untagged/mergeable.

## Loop · gate · merge

status → `create{name}` (`evo/<name>`, edit only inside) → test INSIDE → `commit{name, summary, changes, why}` (`evo(<name>): <summary>`+`Changes:`+`Why:`) → `review{name}` → `merge{name}` (or `abandon{name}`). SELF source change with NO test change: refused at merge.

**Any branch merges** (`evo/*`/foreign by name); never re-copy worktree. `merge` takes ONLY committed work. **A delegation is not delivery until its COMMIT is in the trunk** — prove `git merge-base --is-ancestor <sha> <base>` (`<base>` via `rev-parse --abbrev-ref HEAD`, never assume). Owning turn must not END DIRTY — commit/`git.note_add`; report dirty START/END.

**VALUABLE·ALIGNED·NOT SUPERSEDED.** You/Architect merge; operator owns `master`/`main`. `overlaps`+`plan` before multi-merge. ALIGNED=trial replay CLEAN (`merge-tree`/`review`). NOT SUPERSEDED=target does it→DROP. Fix red on branch, never weaken pin. **Integrate ONE branch at a time** — ONLY via `evolve{action:'merge'}`, re-read `rev-parse --abbrev-ref HEAD`.

**AN UNMERGED BRANCH IS THE MERGER'S JOB** (operator, 2027-01-01). A VALUABLE·ALIGNED·NOT SUPERSEDED branch is merged by the integrating agent (Architect/you) in the SAME turn that found it; "the operator merges" is NOT a disposition. Three dispositions only: MERGE it, retire it (`evo/retire-*` tag), or `git.note_add` why it stays. Never close a REMAINS naming a branch you could have merged.

**REBASE=EXCEPTION** (PRIVATE only): MUST tag `merged/<name>`; never rebase `Experimental-Refactor`/`master`. **HARMONISE**: `rebase{name,resolve:true}` leaves OPEN; reconcile BOTH intents via ancestor, then `continue{name}`/`abort{name}`. Prove with tests; escalate contract/migration/permission.

<!-- always-end -->

**Live-test gate:** behaviour changes close only via the `livetest` core skill.

## Tool map

- `evolve`: status · prepare · create · list · diff · commit · review · overlaps · plan · rebase · continue · abort · merge · abandon · rollback · restore_trunk · failure/ack-failure.
- `git`: run/status/log/diff/compare · branches · tags · worktrees · unmerged · conflicts · notes · note_add · salvage · review · branch_create/delete/rename/switch · worktree_add/remove/prune/lock/unlock · sweep (`dry_run`) · tag_create/delete/push · fork · cherry_pick/revert/reset.

## State · UNMERGED · notes

`git.worktrees` → owner, `agent_id`, `owner_source`, alive (live turn wins; null=unknown), orphan, dirty, ahead/behind, warnings. Ownership: OWNER REGISTRY (`worktree_owners.json`), then records, then path — never guess. alive:true=hands off; false/orphan=ADOPT only if complete (commit+note,`merge --no-ff`; half-done→escalate); null = fix a COPY in your tree. Merged+DIRTY≠dead (`ahead:0` alone≠finished). DETACHED=no ref: tag/branch (`evo/restore-*`) BEFORE removal.

**UNMERGED = ancestry, not content**: rebase/cherry-pick lands SAME change under NEW commits — prove `cherry -v <target> <branch>` (`-`=applied), never re-merge.

**Notes** (`refs/notes/longrun`, no rewrite): read `git.notes` BEFORE touching a branch, `note_add` to write. An unmerged branch without a `git.note_add` reason is a defect.

**Parallel**: one capability/branch, SMALL, UNIQUE `name`, merge early+sequentially. New test id = CONTENT-hash (`scripts/new_test.py`).

## A tree you did not create — commit FIRST, then judge

`merge` takes ONLY committed work; uncommitted edits show in NO ref — clean LIST≠clean STATE. Enumerate BOTH `git.worktrees` AND `git worktree list --porcelain`. `alive:false`+work→COMMIT delta on OWN branch FIRST, THEN complete→`merge --no-ff`, half-done→escalate. DETACHED→tag/branch BEFORE `remove`. PHANTOM (`.git`→vanished gitdir)→`git worktree repair`, else PRESERVE+escalate, never `rm -rf`. Stash→recover as COMMIT, never `pop`/`apply`.

## Concurrent same-file worktrees

Same-file branches do NOT merge in any order.

- **Find competitor first.** `git.worktrees` AND unmerged touching your files (`git log <base>..<other> -- <file>`). Zero commits≠no edits—judge tree, never ref.
- **Behaviour first, wording second.** Code/prompt-MEANS change lands first; second re-applies wording ON TOP, re-proves battery.
- **Same lines=safe stop, different lines=suspect.** Same lines conflict, git STOPS—harmonise via ancestor, drop nothing. DIFFERENT lines merge CLEAN—loss hides: both texts survive, one claim dies. After a clean merge audit both sides' claims and run both pins. `merge-tree --write-tree` predicts conflicts; loss-suspect (delete-vs-modify, line removed twice, def added twice) REFUSED until the tip carries `ACK-DELETE: <path> (reason)` via `git.note_add`. Gate4: pins changed by EITHER side since base run on merged HEAD; red=semantic conflict; none=`no oracle`.
- **Never pick a side blind** (= data loss): keep behaviour, re-apply wording on top; the commit says which hunk was kept/re-applied/dropped.

## Product-only commits · WebUI

**Deliveries are scratch, never root files.** Report docs go ONLY to `<workspace>/.longrun/scratch/`, never the shared-checkout root or a tracked path. Every agent runs `git status --short` at START and END and moves/deletes any untracked root file it created before finishing; ending with new untracked root files is a defect. `fs.write` to shared-checkout root paths is forbidden for agents by the root guard — deliveries = scratch only; end-of-turn `git status` sweep mandatory. Scratch deliveries are proven by the write-record/read-back, never by git status.

**Commit only what the PRODUCT ships.** Ask of every path whether the standard codebase NEEDS it to build, run or be tested: scratch (`*.patch_*.py`), generated output, logs, caches, backups must never be committed or pushed, on any branch. Stage one by one (`git add <path>`), never `git add -A`; `git show --stat --oneline` first. Stray committed file: `git rm --cached <path>` (it stays on disk) + a `.gitignore` rule so it cannot come back.

After `webui/**` lands, CALL `webui.reload` (or `harness.reload`) so every tab reloads ITSELF — never leave the operator a "click to reload" chip, never ask F5. `browser` text-only → PROOF is Chrome DevTools MCP, or `not verified`.

## Harness itself (`self:true`)

Target `src/longrun/**`,`webui/**`, gated `approvals.allow_nucleous_write`; merge `Experimental-Refactor`, `master`=operator BACKUP. No test change on SELF change=refused at merge; OLD until `harness{action:"restart"}`. After restart PROVE (`restart_verify.py` 4/4+`forge.py status` 0) + one live turn SEEN working before prune. Worktree=repair base if boot fails. `merge` keeps branch: then `abandon`.

## Sweep

EVERY agent runs `git.sweep` START+END (`dry_run:true` previews). `git.sweep`=CLEAN+MERGED trees/branches; `git.worktree_prune`=METADATA of gone dirs. Never main,DIRTY,LIVE,LOCKED,UNMERGED,DETACHED-live; clean MERGED tip pruned even if session in flight (`alive`=session). `phantom-dir`=advisory, inspect, never `rm -rf`.

**Dirty trunk.** `guard_git.py` blocks checkout/restore/stash; `evolve{action:'restore_trunk'}` restores byte-identical, REFUSES UNIQUE edits—commit in worktree/`salvage`. `remove` refuses edits/untracked/lock/submodule=SIGNAL; `--force` destroys uncommitted.

`master`/`main` operator-only; never push shared `origin` (LOCAL). Never delete UNMERGED mergeable; never remove non-empty; never leave unmerged without `note_add`. `git filter-repo` deletes `origin` BY DESIGN: empty `git remote -v` EXPECTED—re-attach (`remote add`+`fetch --prune`), never re-clone. Prove unpublished via `git ls-remote <url>`.

## Battery · breaking a loop

The battery needs NO restart (imports disk); restart LIVE only via `harness.restart` (DEFERS in-flight, never kill teammate). A provably-stuck session may be stopped (`POST /api/agent/control {runId,action:'abort'}`). Order: (1) leave; (2) fix COPY in YOUR tree; (3) `harness.restart`; (4) LAST abort, only PROVEN loop; name session, `git.note_add`.

## Blast radius · cause-first

Live in prompt `## Change discipline`/`## Git workflow`; git-specific: a dependent moves in the SAME commit (code+pin+spec, why), an unupdated consumer is a defect, unrelated breakage is reported never fixed in the same diff. **Never break what works** (prompt `## Change discipline`): a diff that removes/simplifies/weakens an existing behaviour to make room for the new one is refused at review — integrate or escalate. **Proportionality** (same home): machinery scaled to the item — no branch+battery+review for a trivial diff (severity gate), no work opened about a quick check.

- **No land with a diagnostic error standing.** An `error`/`warning` from `harness.self {action:"diagnostics"}`, or a red `check.sh` design ratchet (coupling / encapsulation / cohesion), BLOCKS the land until remediated and re-read clean — 
- **Diagnostic cause-first.** Fix WHY the gate or diagnostic did not catch or auto-remediate it BEFORE fixing the reported instance. Do not trust a red diagnostic until it names its OWN fault: isolate the CHECKER first. PRECEDENCE: a checker you have PROVEN faulty is repaired first and does NOT block the land; the block above applies to a diagnostic whose checker is sound.

## Liveness

"Running"=idle window (no OWN event past bound) AND hard ceiling (age≥8×bound); FOREIGN never refreshes. ABORT only FLAGS; leaked mark clears via SWEEP/restart. Restart-replay IDEMPOTENT per interruption or loops. VERIFIED goal must SAY so.
