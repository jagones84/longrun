---
name: gitevolve
description: "The ONE git + evolve workflow for ANY codebase and the harness (`self:true`): isolated worktrees (detect-first, never nest), audited `--no-ff` merges, REBASE exception, conflict harmonisation, `git.*`/`evolve.*` map, worktree states, notes, product-only commits, sweep, stopping a run-away session. Triggers: git, worktree, branch, merge, rebase, conflict, unmerged, dirty trunk, note, commit, prune."
origin: longrun
always: true
---

# Gitevolve — one git/evolve workflow

`evolve` changes a git codebase in an isolated worktree, proves it, merges it back. Default = ACTIVE WORKSPACE repo; `repo:<path>` = ANY checkout; `self:true` = the harness. SINGLE source: prompt, `architect.md` and tool descriptions POINT here — never hand-run `git worktree`.

## Worktrees

- **ONE writer per checkout.** The shared checkout is READ-ONLY for agents: a DIRTY tree you did not make is another writer — WAIT, ISOLATE in a linked worktree, or ASK; never `stash`/`clean`/overwrite. A DIRTY trunk is NEVER yours to clean or rebase — recover it with `restore_trunk`. Isolate from the always-clean COMMITTED base (`git worktree add ~/.config/superpowers/worktrees/<project>/<branch> -b <branch> <base>`); dirty files stay with their owner. `scripts/hooks/guard_git.py` blocks commit/add/reset/checkout/switch/clean/stash there and any push to main/master (exit 2; 126 on a hand-run merge).
- **Detect first, never nest.** `git rev-parse --git-dir` vs `--git-common-dir` (`pwd -P`): equal = create one; different = already linked (work there). Non-empty `--show-superproject-working-tree` = submodule, treat as normal.
- **Where.** Operator preference; else `.worktrees/`/`worktrees/` (gitignored: `git check-ignore -q`), then `~/.config/superpowers/worktrees/<project>/`, else `.worktrees/`.
- **Gitignored paths are NOT deliverable via evolve.** Gitignored paths cannot be delivered via an evolve worktree: a worktree never contains them and `evolve.commit` refuses them. Example: `.longrun/rules/` is gitignored and NUCLEOUS_PROTECTED — "protected" does not mean "versioned". A brief scoping such paths must name the sanctioned door instead (`rules.save` / an approved `improve.propose(scope=project)`), never "via evolve worktree ONLY".
- **Fallback + baseline.** `worktree add` denied: say so, work in place. Auto-detect setup (`package.json`→npm install, `Cargo.toml`→cargo build, `requirements.txt`/`pyproject.toml`→pip install, `go.mod`→go mod download), run the suite once: RED = stop and report — a red baseline makes later failures unattributable.
- **Close a merged branch**: `git worktree remove <path>` + `git branch -d <branch>` (`-d`, never `-D`; never a non-empty tree).
- **RETIRE a branch that can NEVER merge** (`--no-merged` counts ANCESTRY, so a recovered stash, a rejected experiment or a rebase-superseded change shows forever): prove it cannot merge (`git cherry -v <target> <branch>` all `-`, or a recorded rejection/note) → `git tag -a evo/restore-<slug> <branch> -m "<why>"` → `git branch -D <branch>`. The TAG keeps the commit reachable so `-D` is safe; never `-D` an UNTAGGED unmerged branch, never retire one that can still merge.

## Loop · gate · who merges

status → `create{name}` (`evo/<name>`, edit only inside) → test INSIDE → `commit{name, summary, changes, why}` (`evo(<name>): <summary>`+`Changes:`+`Why:`) → `review{name}` (BEFORE merge) → `merge{name}` (or `abandon{name}`). SELF source change with NO test change: refused at merge.

**Any branch merges** — `evo/*` or foreign (by name); never re-copy a worktree.

`merge` takes ONLY committed work. **A delegation is not delivery until its COMMIT is in the trunk** — prove it with `git merge-base --is-ancestor <sha> <base>` (`<base>` = the checkout's own integration branch, READ it, never assume). A turn owning a worktree must not END DIRTY — commit, or `git.note_add` the remainder; a silent dirty tree is a DEFECT. Report the dirty count at START vs END.

**VALUABLE · ALIGNED · NOT SUPERSEDED.** You (or the Architect as integrator of last resort) merge; the operator owns `master`/`main`. `overlaps`+`plan` before a multi-merge. ALIGNED = the trial replay onto the target is CLEAN (`git merge-tree`/`review`, never rebasing to test). NOT SUPERSEDED = read the diff; target already does it → DROP your hunk. A red suite is fixed on the branch, never by weakening a pin. Syntax-gate `py_compile`/`node --check`. **Integrate ONE branch at a time** — land ONLY via `evolve{action:'merge'}`, re-reading `git -C <main> rev-parse --abbrev-ref HEAD` first.

**REBASE is the EXCEPTION** (PRIVATE branch only): it hides the branch, so MUST tag `merged/<name>`. Never rebase `Experimental-Refactor`/`master`. **HARMONISE conflicts**: `rebase{name, resolve:true}` leaves the branch OPEN with the files named; reconcile BOTH intents via the common ancestor, then `continue{name}` (refuses on markers) or `abort{name}`. No marker, no dropped side; prove with tests; escalate contract/migration/permission changes.

## Tool map

- `evolve`: status · prepare · create · list · diff · commit · review · overlaps · plan · rebase (resolve:true leaves OPEN, tags `merged/<name>`) · continue · abort · merge · abandon · rollback · restore_trunk · failure/ack-failure.
- `git`: run/status/log/diff/compare · branches · tags · worktrees · unmerged · conflicts · notes · note_add · salvage (`include_untracked:false`) · review · branch_create/delete/rename/switch · worktree_add/remove/prune/lock/unlock · sweep (`dry_run`) · tag_create/delete/push · fork · cherry_pick/revert/reset.

## State · UNMERGED · notes · parallel

`git.worktrees` → owner, `agent_id`, `owner_source`, alive (a live turn wins; null = unknown), orphan, dirty, ahead/behind, warnings. Ownership from the OWNER REGISTRY (`worktree_owners.json` in the data home, `<data>`: `~/.longrun/data/`), then records, then path — DATA, never guess. alive:true = hands off; false/orphan = ADOPT only if complete (commit + note, `merge --no-ff`; half-done → escalate); null = fix a COPY in your tree. Merged branch + DIRTY tree is NOT dead (`ahead:0` alone is not finished — uncommitted edits show in no ref, only in the working tree). DETACHED = no ref: tag/branch (`evo/restore-*`) BEFORE removal. A branch ref is NOT state — enumerate WORKTREES.

**UNMERGED = ancestry, not content**: rebase/cherry-pick lands the SAME change under NEW commits, so prove with `cherry -v <target> <branch>` (`-` = applied), never re-merge; `git.unmerged` `missing == 0` = superseded.

**Notes** (`refs/notes/longrun`, no rewrite): read `git.notes` BEFORE touching a branch, `note_add` to write. A decision another agent would re-derive is INCOMPLETE until a note; an unmerged branch without a `git.note_add` reason is a defect.

**Parallel**: one capability per branch, SMALL, UNIQUE `name` per caller, merge early and sequentially. New test id = CONTENT-hash (`scripts/new_test.py "<what>"`), never sequential.

## Orphan / detached / phantom tree — commit its work FIRST, then merge (2026-12-12)

`merge` takes ONLY committed work and uncommitted edits show in NO ref — a clean branch LIST is not a clean STATE. Before judging any tree you did not create, enumerate BOTH layers: `git.worktrees` (alive/orphan/dirty per tree) AND `git worktree list --porcelain` (dirs no registration covers). `alive:false` + work left -> COMMIT that delta on its OWN branch FIRST (`evo(<name>): …`), THEN judge: complete -> `merge --no-ff`, half-done -> escalate (never invent). A DETACHED tree has no ref at all — give it one FIRST (`salvage`/`evo/restore-*` tag) BEFORE any `remove`, or the work is lost. A PHANTOM dir (`.git` link to a vanished gitdir) is unreadable -> `git worktree repair` (or register it), else PRESERVE + escalate, never `rm -rf` (`worktree_prune` drops metadata only). A found stash is recovered as a COMMIT (materialise `keep/stash-<n>` on a branch/tag), never a `pop`/`apply`. Only then `merge --no-ff`; `-d`-prune ONLY a tree that is CLEAN and whose tip is an ANCESTOR of the target; a branch you do NOT land gets a `note_add` reason.

## Concurrent same-file worktrees — order + no-loss

Two branches editing the SAME file do NOT merge in any order: order is decided, never indifferent.

- **Find the competitor first.** Enumerate worktrees (`git.worktrees`: owner, alive, dirty, age) AND unmerged branches touching your files (`git log <base>..<other> -- <file>` per ref). A branch with zero unmerged commits can still hold uncommitted edits — judge the working tree, never the ref alone.
- **Land the behaviour change first, the wording second.** The branch that changes what the code DOES (or what a prompt MEANS) lands before the branch that only rewords the same region; the second re-applies its wording ON TOP and re-proves the battery. The reduced text wins over the original when its pins stay green — the green suite IS the proof — and the wording hunk is re-applied after it, never instead of it.
- **Same lines = safe stop, different lines = suspect.** Edits to the SAME lines conflict and git STOPS you — harmonise both intents via the common ancestor, drop nothing silently. Edits to DIFFERENT lines merge CLEAN and that is exactly where loss hides: the merge can keep both texts while one claim dies. After every clean same-file merge, audit each side's claims in the merged tree (grep each changed symbol in its new home) and run both branches' pins. `merge{name}` ENFORCES the mechanical part before anything is attempted: a `merge-tree --write-tree` dry-run predicts conflicts by path (tree untouched), and a loss suspect — one side deletes a path the other modifies, both sides remove the same original line, or both sides ADD the same definition — is REFUSED until the tip commit body carries `ACK-DELETE: <path> (reason)` (record it with `git.note_add`); post-merge, every branch path must exist in HEAD or the verdict is RED with the restore tag. Gate 4 — test oracle on the MERGED tree (SAM-lite, arXiv 2310.02395): acceptance pins changed by EITHER side since the base run on HEAD as merged; a red pin is a semantic conflict across different files, verdict RED with the restore tag. No pin changed on either side = honest `no oracle` signal, never a silent pass.
- **Never pick a side blind.** A conflict resolved by taking one whole side is data loss. Overlapping hunks keep the behaviour change and re-apply the wording part on top; say in the commit which hunk was kept, which re-applied, which dropped as superseded and why.

## Product-only commits · WebUI proof

**Deliveries are scratch, never root files.** Delivery/report/summary documents an agent produces go ONLY to `<workspace>/.longrun/scratch/` — never as new files at the shared-checkout root or any tracked path (measured 2026-12-26: `FIX-DELIVERY-FINAL.md` etc. dirtied `Experimental-Refactor`; `guard_git` blocks git mutations, not `fs.write`). Every agent runs `git status --short` at START and END of its turn (see Sweep below) and moves/deletes any untracked root file it created before finishing; a turn that ends with new untracked root files is a defect, not a delivery.

Enforcement (J53 hardening, separate from the rule above): `fs.write` to shared-checkout root paths is forbidden for agents by the root guard — deliveries = scratch only; an end-of-turn `git status` sweep is mandatory and untracked root files must be moved to scratch before merge/finish. Scratch deliveries are proven by the turn write-record/read-back, never by git status; a status surface listing `.longrun/scratch` as changes/untracked is a bug in that surface (`repogit.status`) — fix it there, never by moving the delivery.

**Commit only what the PRODUCT ships.** Ask of every path whether the standard codebase NEEDS it to build, run or be tested: scratch (`*.patch_*.py`), generated output, logs, caches, backups must never be committed or pushed, on any branch. Stage one by one (`git add <path>`), never `git add -A`; `git show --stat --oneline` first. Stray committed file: `git rm --cached <path>` (it stays on disk) + a `.gitignore` rule so it cannot come back.

After a `webui/**` change lands (merge or restart), CALL `webui.reload` (or the `harness.reload` twin) so every open tab reloads ITSELF — never leave the operator a "click to reload" chip, and never ask them to press F5: the harness tool exists for exactly this (one owner: `promoted/webui.publish_reload`; a dead-end `location.reload()` in a tool docstring is not the door). `browser` is text-only, so post-change PROOF is Chrome DevTools MCP, or `not verified`.

## Blast radius — change only what the change needs (2026-12-15, operator order)

A diff must contain only the goal of the change and the dependents it provably
drags along (found by grepping every changed symbol). Everything else stays
byte-identical.

Never change behavior, output or wording nobody ordered. When in doubt, keep
the visible behavior and ask one question.

A dependent moves in the same commit — code, pin and spec together — with one
line saying why. An unupdated consumer is a defect. Unrelated breakage is
reported, not fixed in the same diff, unless ordered.

## First fix the CAUSE, then the error (2026-12-28)

A diagnostic error is a SYMPTOM of a hole in the harness that let it escape its
own auto-detection. Fix the CLASS first, not only the instance.

- **Order.** (1) Name the harness cause that let the error pass uncaught — a
  missing cadence, an unwatched path, a check that never ran — and close it with
  a general, architectural fix, so the whole class is caught next time. (2) THEN
  fix the specific error. An instance-only patch is a defect: the next one
  returns through the same hole.
- **A land is NOT accepted with a diagnostic error standing.** The health/
  diagnostic read (and `evolve{status}`) must be free of design errors before
  merge — a green battery next to a live diagnostic error is not a green land.
- The general fix lands in the HARNESS (a check, a cadence, a gate), never only
  in the one file that broke (see preship, "abstraction").

## The harness itself (`self:true`)

Target `src/longrun/**`,`webui/**`, gated by `approvals.allow_nucleous_write`; merge branch `Experimental-Refactor`, `master` = operator-only BACKUP. No test change on a SELF source change = refused at merge; code stays OLD until `harness{action:"restart"}`. After the restart PROVE it (`restart_verify.py` 4/4 + `forge.py status` exit 0) then one real turn on the live surface — done only when the change is SEEN working in general, before any prune. The worktree is the repair base if the boot fails and the watchdog rolls back. `watchdog.py` HARD-LOCKED. `merge` keeps the branch: then `abandon` (never abandon UNMERGED).

## Sweep · boundaries

EVERY agent runs `git.sweep` at START and END (`dry_run:true` previews). TWO prunes, NOT the same: `git.sweep` removes CLEAN+MERGED trees and branches; `git.worktree_prune` drops the METADATA of gone dirs. Sweep never touches the main checkout, DIRTY, LIVE owner, LOCKED, UNMERGED, or a DETACHED tree with a live owner; a clean MERGED tip IS pruned even when its session has a turn in flight (`alive` = the session, not the tree; `was_alive` recorded). `git.worktrees` reports `phantom-dir` leftovers (advisory — inspect, never `rm -rf` an unverified tree). One tree by hand: dirty+dead → `salvage` + note; half-done → escalate; locked → unlock; detached → tag first; phantom → prune (metadata only; if MOVED, `worktree repair`).

**Dirty trunk.** `guard_git.py` blocks checkout/restore/stash; `evolve{action:'restore_trunk'}` restores byte-identical paths and REFUSES UNIQUE edits by name — commit those in a worktree or `salvage`; `ok` only if nothing refused.

`remove` refuses on edits/untracked/lock/submodule — a SIGNAL; `--force` destroys uncommitted changes; removing a tree never deletes its branch.

`master`/`main` operator-only; never push a shared `origin` (experiments LOCAL). Never delete an UNMERGED branch that can still merge (RETIRE a never-merge one first, §Worktrees); never remove a non-empty worktree; never leave a branch unmerged without a `note_add` reason. `git filter-repo` deletes `origin` BY DESIGN: an empty `git remote -v` afterwards is EXPECTED, not a lost repo — re-attach (`git remote add origin <url>` + `git fetch --prune` + upstreams), never re-clone over a live checkout. Prove the remote exists before claiming a branch unpublished: `git ls-remote <url>`, never local config.

## Battery · breaking a loop

The battery needs NO restart (it imports from disk); restart is for the LIVE service only, via durable `harness.restart` (DEFERS while another turn is in flight — never kill a teammate's turn). A turn that LOOPS (same call/arg, re-deriving what a note answers, fighting one dirty checkout) costs more than it delivers: when a provably-stuck session blocks a correct result you ARE authorised to stop it (`POST /api/agent/control {runId, action:'abort'}` / `POST /api/chat/abort`; `control abort` on the CLI). Order: (1) leave it alone; (2) fix a COPY in YOUR worktree; (3) `harness.restart` — ALLOWED, DEFERS an in-flight turn, never kills it; (4) LAST RESORT the abort, only for a PROVEN loop. Never kill a healthy teammate turn: say why, name the session, leave a `git.note_add`.

## Liveness · restart idempotence · a verified goal says so (2026-12-13)

A "running" mark is a LIVENESS signal, not a one-shot claim: it is bounded BOTH by an idle window (the turn published nothing of its OWN past the stale bound) AND by a hard ceiling (registration age >= 8 × the stale bound), and a FOREIGN event for the same session (`chat.user`, `chat.run`, `goal.*`, `session.*`, a restart notice, another agent's message) must NEVER refresh it — only the turn's OWN events do. An ABORT only FLAGS a session: it cannot reap a registration whose turn is already gone, so a leaked mark is cleared by the SWEEP (the bound firing) or by a restart — never by the abort. A restart-continuation replay must be IDEMPOTENT per interruption (a durable guard keyed by the interrupted turn plus the recent transcript), or the session loops forever, resuming the SAME interruption again and again. And a VERIFIED goal must SAY so in the chat — a completed goal that just vanishes is a silent lie; the not-verified end says so too.
