---
name: self-evolve
description: "Strategy for EVOLVING a codebase safely: multi-branch self-modification inside isolated git worktrees, merging the branches without collisions, and HARMONISING merge conflicts instead of abandoning them. Read BEFORE any evolve cycle, especially when several experiments run in parallel (you, a team member or a subagent). `evolve` acts on the ACTIVE WORKSPACE by default; `evolve{self:true}` targets the harness ITSELF (longrun), gated by the operator switch approvals.allow_nucleous_write. Trigger on 'evolve', 'self-evolve', 'rewrite the harness', 'parallel branches', 'worktree', 'merge conflict', 'harmonise', 'help the harness improve itself'. IT: 'evolvi il codice', 'riscrivi l'harness', 'branch paralleli', 'conflitto di merge', 'migliora l'harness', 'automodifica'."
origin: longrun
---

# Evolve — changing code safely in isolated worktrees

`evolve` changes a codebase through an isolated git worktree, proves the change, then
merges it back. By DEFAULT it acts on the ACTIVE WORKSPACE repo — the folder of the
SESSION that calls it — and you may point it at ANY OTHER checkout with an explicit `repo`
path (another workspace, or a repo outside the current one). `evolve{self:true}` targets
the HARNESS ITSELF (`src/longrun/**`, `webui/**`), which needs the operator switch
`approvals.allow_nucleous_write` (read it via `evolve{action:"status"}`; you can never
enable it). The mechanics are the ONE tool `evolve` — never hand-run `git worktree`.

## The loop (one experiment)

1. `evolve{action:"status"}` — read the target (repo, branch) and, for SELF, MODE: ON/OFF;
   note the open experiments.
2. `evolve{action:"create", name:"<name>"}` — a worktree on `evo/<name>` off a TAGGED base
   commit. Edit ONLY inside the returned path (the shared checkout stays untouched).
3. Run the tests INSIDE that worktree. A SELF source change with NO test change is REFUSED
   at merge.
4. `evolve{action:"commit", name, summary, changes, why}` — the ONE legal message
   (`evo(<name>): …`). Never `git commit` by hand: a non-conforming tip is refused.
5. `evolve{action:"review", name:"<name>"}` — model-free GitLens-level read: risk signals,
   blame, impact; fix what it flags.
6. `evolve{action:"merge", name:"<name>"}` — lands on the target branch, tearing a restore
   tag FIRST. A SELF merge leaves the running code OLD until `harness{action:"restart"}`.
   The restart ticket must not force a page navigation: the current WebUI stays visible,
   reconnects to the new process and refreshes data in place. New front-end code is offered
   through the explicit build-version reload chip.
   Or `evolve{action:"abandon", name}` if it failed.

## WebUI updates and visual proof

- Never force `location.reload()` when a service worker takes over or just to prove a
  deploy. New workers wait for the current page to close; the build chip offers the new
  shell when the operator is ready to load it.
- Refresh changing data in the visible component, not by replacing the full page or panel.
  Skip a paint when the data fingerprint is unchanged; preserve the focused control and
  the visible graph row when a changed graph is painted.
- Longrun's `browser` tool fetches readable text; it is not Chromium and cannot prove
  rendered geometry, screenshots, console state or user interaction. For visual proof,
  use Chrome DevTools MCP in the developer environment on the operator's existing page.
  If that tool is unavailable, report the rendered result as `not verified`.

## Harmonising a conflict (never abandon a side)

When an experiment is BEHIND after another merge, bringing it up to date conflicts. Do NOT pick a
side blindly. DEFAULT: merge the TARGET INTO the branch (`git -C <worktree> merge <target>`) and
harmonise there, then land with an audited `merge --no-ff`. The `evolve` rebase helper below is the
EXCEPTION (a PRIVATE branch, when rebase is clearly simpler) — a rebase linearises and HIDES the
branch, so `evolve{action:"rebase"}` TAGS `merged/<name>` automatically (a manual `git rebase` must
tag it by hand) so the branch does not vanish from the graph:

1. `evolve{action:"rebase", name:"<name>", resolve:true}` — the conflict is LEFT OPEN in
   the worktree and the conflicting files are named (a plain `merge`/`rebase` aborts).
2. Read BOTH sides' intent, the common ancestor and the surrounding code; reconcile each
   file so the COMBINED behaviour is the one the product must keep — never discard a whole
   side, never leave a marker (`<<<<<<<`, `=======`, `>>>>>>>`).
3. `evolve{action:"continue", name:"<name>"}` — it REFUSES while markers remain, stages the
   resolved files and finishes the operation (a new conflict stops again and names files).
4. Re-run the tests INSIDE the worktree, then `review` and `merge`.
5. `evolve{action:"abort", name:"<name>"}` gives up and restores the pre-operation state.

ESCALATE to the operator instead of forcing a resolve that changes a public contract, a
data migration, a permission rule or product behaviour: a clean merge is not proof the
intent survived — compare contracts and generated artifacts, and run the consumers' tests.

## Parallel rules — the anti-collision discipline

- **One capability per branch.** A branch that does two things is two branches that will
  collide. Keep each branch SMALL (blast radius = few files, short diff).
- **A unique name per caller.** You, a team member and a subagent each `create` their OWN
  `name`; the tool gives each its own worktree.
- **Check BEFORE you merge many.** `evolve{action:"overlaps"}` lists which OPEN experiments
  touch the SAME files (`disjoint:true` ⇒ any order). `evolve{action:"plan"}` returns the
  merge ORDER: disjoint first; overlapping ones grouped in CHAINS, smallest diff first, the
  rest `needs-rebase`. Merge the aligned ones (audited `--no-ff`), bring the ones left behind up
  to date — merge the target INTO the branch by default, or rebase only a PRIVATE branch when
  clearly simpler — then merge again.
- **A branch view is NOT the state — count the working trees.** A branch with 0 unmerged
  commits can still hold UNCOMMITTED edits that no ref shows. `status` gives each
  experiment's `path` and `ahead`/`behind`; `merge` takes ONLY committed work — `commit`
  first.
- **Integrate only what is VALUABLE, ALIGNED and NOT SUPERSEDED.** Prove it ALIGNED with a TRIAL
  merge (a `--no-commit --no-ff` merge that replays with NO conflict, then `git merge --abort`) —
  do NOT rebase to test that, it linearises and HIDES the branch. Then read the DIFF. When the target already
  does what your hunk does — as well or better — the hunk is SUPERSEDED: DROP it and land
  only the part that is still unique. A merged duplicate is a second truth, not a merge.
- **A new acceptance test takes a CONTENT-hash id — never a sequential number.** Create it
  with `python3 scripts/new_test.py "<what it locks down>"`: it mints `<12hex>_<slug>.py`
  in `tests/acceptance/` (an atomic claim, refused if the file exists) and the battery finds
  tests by content (`*.py` minus `NON_TESTS`), so two agents cannot collide on a number.
- **A branch that reddens the suite is NOT mergeable.** Fix the BRANCH, never weaken a pin;
  update an expectation only when the new behaviour is intended, and say why. Syntax-gate
  the merge: `python3 -m py_compile` on the changed Python, `node --check` on the changed
  WebUI script.
- **Merge one at a time with an AUDITED `--no-ff`; rebase only as the exception.** `evolve{action:"merge"}`
  already lands `merge --no-ff`, so the merge node shows WHAT entered and from WHERE (who/how many
  agents) and the branch stays visible in the graph. Rebase a PRIVATE branch only when it is clearly
  simpler; `evolve{action:"rebase"}` then tags `merged/<name>` AUTOMATICALLY so the branch does not
  vanish (a manual `git rebase` must tag it by hand). After a merge the running code is OLD until a
  SELF `harness{action:"restart"}`.
- **A shared decision is a NOTE, or it is lost.** When you decide something another agent would
  otherwise re-derive (why a branch stays unmerged, why an odd commit exists, a merged-but-kept
  prototype), WRITE it with `git.note_add` under `refs/notes/longrun`; READ notes (`git.notes`)
  before touching a branch. A silent decision is a defect.

## Boundaries (never cross)

- **`master`/`main` are operator-only.** Never fast-forward or merge into them; never push
  the shared upstream (`origin`) — experiments stay LOCAL unless the operator set their own
  fork.
- **`src/longrun/watchdog.py` is immutable** — hard-locked; no switch lifts it.
- **Do not enable the switch**, do not hand-edit the target branch, do not delete a base
  tag: it is the restore record.
- **Remove the dead experiment.** `merge` does NOT remove the worktree/branch: after a
  successful merge call `evolve{action:"abandon", name}` (its base tag stays as the record).
  Never abandon an UNMERGED experiment — the work would be lost. A MERGED experiment whose
  worktree is still DIRTY is not dead either: commit the new edits and merge the delta; the
  branch dies only when the tree is clean AND its tip is an ancestor of the target.
