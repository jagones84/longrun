---
name: evolve
description: "The ONE git + evolve workflow for ANY git codebase in the workspace (default) and for the harness ITSELF (`self:true`). Covers: isolated worktrees, commit-your-own-work, who merges whom, audited `--no-ff` vs REBASE-the-exception (+`merged/<name>` tag), conflict HARMONISATION, the `git.*`/`evolve.*` tool map, telling ALIVE vs STOPPED vs DIRTY worktrees, notes/labels other agents must not re-derive, and product-only commits. Read BEFORE any change to a repo or a branch. Trigger on 'evolve', 'worktree', 'branch', 'merge', 'rebase', 'conflict', 'harmonise', 'unmerged', 'who worked', 'note', 'commit', 'push'. IT: 'evolvi', 'branch', 'merge', 'rebase', 'conflitto', 'worktree', 'chi ha lavorato', 'nota', 'commit'."
origin: longrun
always: true
---

# Evolve — the git workflow for ANY codebase (and the harness itself)

`evolve` changes a git codebase through an isolated worktree, proves it, then merges it back. It is NOT harness-only: by DEFAULT it acts on the ACTIVE WORKSPACE repo (the calling SESSION's folder) and you may point it at ANY checkout with an explicit `repo:<path>`. The harness ITSELF (`evolve{self:true}`) is a SEPARATE target needing the operator switch `approvals.allow_nucleous_write` — see **## The harness itself**. This section is the SINGLE source: the built-in prompt, the `architect.md` role and the tool descriptions POINT here; none restates it. The mechanics are the ONE tool `evolve` — never hand-run `git worktree`.

## Git workflow — one writer, audited merges

- **ONE writer per checkout.** The shared checkout is READ-ONLY for agents: if the shared tree is DIRTY and not from you, another writer owns it — WAIT, ISOLATE in a linked worktree, or ASK; never `stash`/`clean`/overwrite their work. Work in a linked worktree: `git worktree add ~/.config/superpowers/worktrees/<project>/<branch> -b <branch> $(git -C <main> rev-parse Experimental-Refactor)`, edit/test/commit THERE.
- **Integrate ONE branch at a time** (smallest blast first) with an AUDITED `merge --no-ff <branch>` from the main path — the merge node records WHEN a branch entered, from WHERE (its second parent) and its name, the trail the operator reads to answer "what changed, by how many agents". Re-read `git -C <main> rev-parse --abbrev-ref HEAD` immediately before the merge (another writer may have moved the tree); after it HEAD must equal `origin/Experimental-Refactor`.
- **REBASE is the EXCEPTION**, only for a PRIVATE branch when clearly simpler (few commits, one direction); it linearises and HIDES the branch, so it MUST tag `merged/<name>` — `evolve{action:'rebase'}` does it AUTOMATICALLY, a manual `git rebase` must tag by hand. NEVER rebase `Experimental-Refactor`/`master` (shared history).
- **HARMONISE any conflict, never abandon a side**: read BOTH intents + the common ancestor; never leave a marker or drop a side to "make it build"; prove it with the tests. Escalate a resolve that changes a contract, a migration or product behaviour.
- **Close a merged branch**: `git worktree remove <path>` + `git branch -d <branch>` — `-d`, never `-D`, and never remove a worktree whose `git status --porcelain` is non-empty.

## The loop (one experiment)

1. `evolve{action:"status"}` — target repo/branch (+ MODE ON/OFF for SELF) and the open experiments.
2. `evolve{action:"create", name:"<name>"}` — a worktree on `evo/<name>` off a TAGGED base commit. Edit ONLY inside the returned path.
3. Run the tests INSIDE that worktree. A SELF source change with NO test change is REFUSED at merge.
4. `evolve{action:"commit", name, summary, changes, why}` — the ONE legal message (`evo(<name>): …` + `Changes:` + `Why:`). Never `git commit` by hand: a non-conforming tip is refused.
5. `evolve{action:"review", name:"<name>"}` — model-free GitLens-level read (risk, blame, impact); fix what it flags.
6. `evolve{action:"merge", name:"<name>"}` — lands on the target branch, tearing a restore tag FIRST. Or `evolve{action:"abandon", name}` if it failed.

**Always commit your OWN work.** An uncommitted change is not delivered: `merge` takes ONLY committed work, and uncommitted edits show in NO ref. Commit on your branch before integrating. **A delegation is not delivery until its COMMIT is in the trunk**: after every delegated task check `git merge-base --is-ancestor <sha> Experimental-Refactor` (harness) or the target branch — a report, a diff or a chat message proves nothing. **A turn that OWNS a worktree must not END with it DIRTY and unaddressed**: commit the delta on its branch, or — if it is genuinely half-done — write a `git.note_add` saying what remains and flag it for the integrator. A silent dirty worktree at turn's end is a DEFECT (it is exactly how WIP cards pile up and work is lost).

## The tool map — `git.*` and `evolve.*`

`evolve` is the CONTROL (worktree lifecycle + audit). `git` is the raw and STRUCTURED git surface over the SAME backend (`core/repogit.py`); prefer `evolve` for the loop and `git` for inspection and one-off ref operations.
- `evolve`: `status` (target + MODE + experiments) · `prepare` (a labelled restore tag) · `create` (worktree on `evo/<name>`) · `list` · `diff` · `commit` (the ONE structured message) · `review` · `overlaps` (which open branches touch the SAME files) · `plan` (merge order: disjoint first, overlapping in chains) · `rebase` (re-attach; `resolve:true` leaves a conflict OPEN; TAGS `merged/<name>`) · `continue` (no markers remain → finish) · `abort` (restore) · `merge` (audited `--no-ff`) · `abandon` (remove a merged experiment; base tag stays) · `rollback` · `failure`/`ack-failure`.
- `git`: `run` (raw CLI, `args` one string) · `status` · `log` · `diff` · `compare` (two refs tip-to-tip, or a SET via `refs`) · `branches` · `tags` · `worktrees` · `unmerged` (branches not merged into the checkout's own branch, with `added`/`missing`) · `notes` · `note_add` · `review` · `branch_create`/`branch_delete`/`branch_rename`/`branch_switch` · `worktree_add`/`worktree_remove`/`worktree_prune`/`worktree_lock`/`worktree_unlock` · `tag_create`/`tag_delete`/`tag_push` · `fork` · `cherry_pick`/`revert`/`reset` (the writes ASK for approval).

## Who merges, and when (VALUABLE · ALIGNED · NOT SUPERSEDED)

You — or, in an org, the Architect/lead as integrator of last resort — merge; the operator owns `master`/`main`. Before merging several call `overlaps` then `plan`. Integrate a branch ONLY when VALUABLE, ALIGNED (a TRIAL `git merge --no-commit --no-ff` replays with NO conflict, then `git merge --abort`; do NOT rebase to test) and NOT SUPERSEDED (read the DIFF: when the target already does what your hunk does, DROP the hunk and land only the unique part — a merged duplicate is a second truth). A branch that reddens the suite is fixed ON THE BRANCH, never by weakening a pin. Syntax-gate before merging: `python3 -m py_compile` on changed Python, `node --check` on the changed WebUI script.

## Is a worktree ALIVE, STOPPED, or DIRTY? (who worked, did they stop)

`git.worktrees` answers, per worktree: `owner` (session/agent/main), `alive` (in-flight turn, else a session file touched < 15 min; `null` = unknown), `orphan` (`true` = a DEAD owner left work), `dirty` (uncommitted count), `ahead`/`behind`, `age_min`. DECIDE: `alive:true` = HANDS OFF (in progress); `alive:false`/`orphan:true` = the owner died — read the diff and ADOPT it ONLY if complete (commit on its branch, integrate, prune, never `-D`), else escalate with the diff; `alive:null` = unknown — fix a COPY in your worktree. A branch ref is NOT the state: enumerate the WORKTREES. A merged branch with a DIRTY worktree is NOT dead — commit the new edits and merge the delta; `ahead:0` with a dirty tree is work waiting to be committed.

## 'UNMERGED' is ANCESTRY, not content

A REBASE or CHERRY-PICK lands the SAME change under NEW commits, so the ORIGIN branch stays "unmerged" while its content is in the trunk. Prove it with patch-id (`git.run` → `cherry -v <target> <branch>`; `-` = already applied) — NEVER re-merge the duplicate. The base is the CHECKOUT's own branch, in ONE place (`repogit.unmerged_branches`); read `git.unmerged` and its COUNTS, never the label: `missing == 0` = fully superseded (nothing to merge); a non-zero `missing` is how many added lines the base does NOT carry — a superseded branch is LEFT in place (never `-D`), and unique content you set aside keeps an `evo/restore-*` tag first.

## Notes — a shared decision, or it is lost

A decision about a branch is a judgement no later agent can recover, so it must live IN the repo (`refs/notes/longrun`: attach to an OBJECT, rewrite no commit, shared by every worktree). Read a branch's notes BEFORE touching it: `git.notes` (no `target`) lists EVERY note with the branches that point at it; `git.notes {target:"<branch|commit>"}` reads one. WRITE with `git.note_add` (`target`, `text`, optional `replace`); an existing note is never overwritten silently (pass `replace:true`). A decision another agent would re-derive (why a branch stays unmerged, why an odd commit exists, a merged-but-kept prototype, which hunk was dropped as superseded) is INCOMPLETE until it is a note — a silent decision is a defect, and a branch left unmerged without a `git.note_add` reason is a defect.

## Harmonising a conflict (never abandon a side)

DEFAULT: merge the TARGET INTO the branch (`git -C <worktree> merge <target>`) and harmonise there, then land with an audited `merge --no-ff`. The `evolve` rebase helper is the EXCEPTION (private branch, clearly simpler) and TAGS `merged/<name>` automatically:
1. `evolve{action:"rebase", name:"<name>", resolve:true}` — the conflict is LEFT OPEN and the files named (a plain `merge`/`rebase` aborts).
2. Read BOTH sides' intent, the common ancestor, the surrounding code; reconcile so the COMBINED behaviour is kept — never discard a side, never leave a marker (`<<<<<<<`, `=======`, `>>>>>>>`).
3. `evolve{action:"continue", name:"<name>"}` — REFUSES while markers remain, stages the resolved files, finishes (a new conflict stops again).
4. Re-run the tests INSIDE the worktree, then `review` and `merge`. `evolve{action:"abort", name}` gives up and restores.
ESCALATE instead of forcing a resolve that changes a contract, migration, permission or product behaviour: a clean merge is not proof the intent survived.

## Parallel rules — the anti-collision discipline

- **One capability per branch**, SMALL (blast radius = few files, short diff). A UNIQUE `name` per caller; each gets its own worktree. Merge early and sequentially — every hour unmerged is divergence.
- **One task = ONE experiment; never spawn a twin.** If a branch/worktree for the SAME task already exists (`evo/<task>`, or a session tree), REUSE it — or merge its delta — instead of creating another. `a78`/`a79`/`a81` for the same job is a DEFECT, not progress: it multiplies orphan worktrees and diverges.
- **A new acceptance test takes a CONTENT-hash id** — `python3 scripts/new_test.py "<what it locks down>"` mints `<12hex>_<slug>.py` in `tests/acceptance/` (atomic claim, refuses an overwrite); never a sequential `vNNNN`.

## Commit only what the PRODUCT ships

Before you stage anything ask of every path whether the standard codebase NEEDS it to build, run or be tested. Scratch files (`*.patch_*.py`, one-off fix or probe scripts), generated output, local configs, logs, caches, backups and personal junk are NOT part of it: they must never be committed or pushed, on any branch. Stage the paths you actually changed, one by one (`git add <path>`), never `git add -A` / `git add .`; read `git show --stat --oneline` (or `git status`) before you commit and confirm the list is exactly the product change. If a stray file reached a commit, take it out of the index (`git rm --cached <path>` — it stays on disk) and add a `.gitignore` rule so it cannot come back.

## WebUI updates and visual proof

Never force `location.reload()` when a service worker takes over or just to prove a deploy; the build chip offers the new shell when the operator is ready, and changing data refreshes in its visible component. Longrun's `browser` tool fetches text; it is NOT Chromium and cannot prove rendered geometry, screenshots, console or interaction — use Chrome DevTools MCP on the operator's existing page, or report `not verified`.

## The harness itself (`self:true`) — separate target, separate rules

Everything above is GENERIC (any workspace codebase). `self:true` adds harness-SPECIFIC facts: target = THIS harness (`src/longrun/**`, `webui/**`), gated by `approvals.allow_nucleous_write` (MODE ON/OFF from `status`; you can never enable it); merge branch `Experimental-Refactor`, `master` is the BACKUP branch and is OPERATOR-ONLY. A SELF source change with NO test change is REFUSED at merge; a SELF merge leaves the running code OLD until `harness{action:"restart"}`, whose ticket DEFERS the exit while another session has a turn in flight (never kill a teammate's turn) and resumes after boot — never force a page navigation. `src/longrun/watchdog.py` is HARD-LOCKED (no switch lifts it). Do not enable the switch, hand-edit the target branch, or delete a base tag (restore record). `merge` does NOT remove the branch: after a successful merge call `evolve{action:"abandon", name}` (base tag stays); never abandon an UNMERGED experiment.

## Housekeeping — no worktree left behind (the sweep)

Run the sweep at the START and END of any task; a clean inventory is part of "done". Enumerate with `git.worktrees` (+ `git.unmerged`), then act ONE tree at a time:
- `alive:true` → HANDS OFF (in progress).
- DIRTY + dead owner (`orphan:true`) → read the diff: complete → commit on its branch, integrate, prune; half-done → escalate with the diff. Never discard unread.
- CLEAN + branch merged/superseded → prune: `git worktree remove <path>` then `git branch -d <branch>` (after `--is-ancestor`).
- LOCKED (`worktree_lock`) → a lock outliving its purpose blocks cleanup: `git worktree unlock <path>` FIRST, then remove.
- DETACHED (no branch) → its COMMIT is on no ref; if you may need it, `tag`/`branch` it (`evo/restore-*`) BEFORE removal — a tag saves COMMITS, NOT uncommitted files.
- Phantom (directory gone but `git worktree list` still shows it) → `git worktree prune` clears the stale METADATA; it never inspects a surviving dirty dir and it is NOT branch cleanup. If the directory was MOVED (not deleted), repair the link instead with `git.run` → `worktree repair <path>` — do NOT prune/delete it.

Rules the commands obey: `git worktree remove` retires the directory AND its metadata, and REFUSES when there are tracked edits, UNTRACKED files, a lock or a submodule — that refusal is a SIGNAL to inspect, never to force. `--force` PERMANENTLY deletes uncommitted changes. NEVER `rm -rf` a worktree (it orphans the record → phantom "branch already checked out" errors); if it happened, `worktree prune`. Removing a worktree NEVER deletes its branch — `git branch -d` is a separate step, only when the tip is merged.

## Boundaries (never cross)

`master`/`main` are operator-only; never fast-forward/merge into them; never push the shared `origin` (experiments stay LOCAL unless the operator set a fork). Never delete an UNMERGED branch (`git branch -d`, never `-D`); never remove a worktree whose `git status --porcelain` is non-empty; never leave a branch unmerged without a `git.note_add` reason.
