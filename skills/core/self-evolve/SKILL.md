---
name: self-evolve
description: "Strategy for evolving LONG itself: safe multi-branch self-modification inside isolated git worktrees, and merging the branches in the right order without collisions. Read this BEFORE any self-evolve cycle, especially when several experiments run in parallel (you, a team member or a subagent). Trigger on 'self-evolve', 'evolve the harness', 'rewrite the harness', 'parallel branches', 'worktree', 'help the harness improve itself', 'selfevolve'. IT: 'evolvi il codice', 'riscrivi l'harness', 'branch paralleli', 'migliora l'harness', 'automodifica'."
origin: longrun
---

# Self-evolve — the strategy of rewriting the harness safely

You MAY rewrite the harness itself (`src/longrun/**`, `webui/**`) — but ONLY inside an
isolated git worktree, and ONLY when the operator's switch `approvals.allow_nucleous_write`
is ON (read it via `selfevolve{action:"status"}`; you can never enable it). This skill is
the STRATEGY: how to decompose the work, run it in parallel, and merge it without making a
mess. The mechanics are the ONE tool `selfevolve` (never hand-run `git worktree`).

## The loop (one experiment)

1. `selfevolve{action:"status"}` — confirm MODE: ON; note the open experiments.
2. `selfevolve{action:"create", name:"<name>"}` — a worktree on `evo/<name>` off a TAGGED
   base commit. Edit the harness ONLY inside the returned path (the main checkout is the
   fallback tree and stays untouched).
3. Run the tests INSIDE that worktree (`bash tests/battery.sh`, the touched family).
   A source change with NO test change is REFUSED at merge — add the test.
4. `selfevolve{action:"commit", name, summary, changes, why}` — the ONE legal message
   (`evo(<name>): …`). Never `git commit` by hand: a non-conforming tip is refused.
5. `selfevolve{action:"review", name:"<name>"}` — model-free GitLens-level read: read the
   risk signals, blame and impact; fix what it flags.
6. `selfevolve{action:"merge", name:"<name>"}` — lands on the integration branch, tearing a
   restore tag FIRST. The running code is still OLD: it loads only after
   `harness{action:"restart"}`. Or `selfevolve{action:"abandon", name}` if it failed.

## Parallel rules — the anti-collision discipline

- **One capability per branch.** A branch that does two things is two branches that will
  collide. Keep each branch SMALL (blast radius = few files, short diff).
- **A unique name per caller.** You, a team member and a subagent each `create` their OWN
  `name`; the tool gives each its own worktree, so nobody blocks anybody.
- **Check BEFORE you merge many.** `selfevolve{action:"overlaps"}` lists which OPEN
  experiments touch the SAME files. `disjoint: true` ⇒ they merge in any order.
- **Follow the plan.** `selfevolve{action:"plan"}` returns the merge ORDER: disjoint first,
  overlapping ones grouped in CHAINS where only the smallest-diff branch merges as-is.
- **Rebase the ones left behind.** After a merge, an overlapping experiment is `behind`;
  merge it and you get a CONFLICT (which now NAMES the files). Run
  `selfevolve{action:"rebase", name:"<other>"}`, re-run the battery INSIDE that worktree,
  review again, then merge.
- **A branch view is NOT the state — count the working trees.** An experiment's work lives in
  its WORKTREE. A branch with 0 unmerged commits can still hold UNCOMMITTED edits that no ref
  shows, so `overlaps`/`plan` (branch-level) never prove "nothing left". `status` gives each
  experiment's `path` and `ahead`/`behind` (`clean` covers the MAIN tree only); judge what
  exists and what is left to merge from the WORKING TREES, not the branch list alone. `merge`
  takes ONLY committed work — `commit` first, then merge.
- **An OPEN experiment is a loose end — integrate it, or say why not.** A prune removes only
  MERGED branches; the open ones must not be left to rot. `status` lists them — merge one ONLY
  when it is VALUABLE, ALIGNED (`rebase{name}` replays with NO conflict) and NOT SUPERSEDED (it
  does not replace a BETTER change landed later — read the DIFF, not the subject). Sequence:
  `rebase{name}` → battery INSIDE the worktree → `merge{name}`. Otherwise leave it and say why.

## Boundaries (never cross)

- **`master` is operator-only.** Never fast-forward or merge into it; never push the shared
  upstream (`origin`) — experiments stay LOCAL unless the operator set their own fork.
- **`src/longrun/watchdog.py` is immutable** — hard-locked; no switch lifts it.
- **Do not enable the switch**, do not hand-edit the integration branch, do not delete a
  base tag: it is the restore record.

## After a merge

Restart to load the new code (`harness{action:"restart"}`), then prove the live surface
(`GET /` = 200). A merged change that was never restarted is not shipped.

**Remove the dead experiment.** `merge` does NOT remove the worktree or the branch, so
without a cleanup merged experiments pile up as dead branches. Call
`selfevolve{action:"abandon", name:"<name>"}` to delete the now-dead worktree and branch
(its base tag stays as the record). Only a MERGED (or genuinely failed) experiment is
removable — NEVER abandon an UNMERGED one, its work would be lost. A branch list that only
grows is a defect.
