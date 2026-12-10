# AGENTS.md — start here (Longrun)

Orientation for an AI agent (or human) landing in this repo. `.agent/` is the
maintainer's local working memory (gitignored, dev checkout only); everything
below is tracked and present in every clone.

This file is the harness's GLOBAL default rule set: it applies to EVERY project.
The operator's own general rules are `Global_rules.md` in `~/.longrun/config/`
(optional, absent by default); project rules live only in
`<workspace>/.longrun/rules/*.md`.

## Read order (do not skip)

1. **`GLOSSARY.md`** — vocabulary; stops `job`/`run`/`turn` drifting.
2. **`docs/adr/`** — hard-to-reverse decisions + rejected alternative.
3. **`docs/ARCHITECTURE.md`** + **`docs/CLI.md`** — wiring and commands.
4. **`docs/TESTING-PLAYBOOK.md`** — testing the harness live.
5. **`CONTRIBUTING.md`** + **`CODING_STANDARDS.md`** — gate and standards.

## The 60-second mental model

- Stdlib-only Python **agent harness** (`src/longrun/`), HTTP `:8790`, SPA
  `webui/index.html`, optional Orbit deck under `src/longrun/orbit/`.
- **Five levels**: `Team (TN) → Job (JN) → Subjob (JN.k) → Agent (AX) → Todo (AX.nY)`.
  An **agent IS a session**. A **job** runs a read-only coordinator PLAN + workers
  in waves; an in-chat `batch` is a **Session Job (SJ<n>)**, dying with the chat.
- **Everything is gated** (`Authorization: Bearer <token>` or `?token=`),
  kept in the service `EnvironmentFile`, never the repo.
- State is files under `data/` (sessions, graphs, runs, edits, events.db, jobs,
  session_jobs).
- The **harness is the model's secretary**: synthetic `nudge` / `observation` /
  `continue` turns, persisted so the chat rebuilds on reload.

## The commands that matter

```bash
bash scripts/check.sh     # syntax + lint + types, ratcheted — after every edit
bash tests/battery.sh     # full deterministic gate; trust its reported count
```

`check.sh` is a **ratchet**: fails when a count *increases* (`pyproject.toml` owns the rules).

## Non-negotiables

- **Skills are local-only** under `skills/` (gitignored); tracked exception:
  `skills/core/repo-orientation`.
- **No secrets in the repo.** `.env.template` is the only tracked env file.
- **Evidence over belief.** A claim needs a number (test count, HTTP status, file field).
- **`ast.parse` after any scripted patch**; never overwrite unrelated user changes.
- **A CLI route is declared once** in `core/forge.py` `ROUTES`; adding a command
  adds its route.
- **Checkpoint large refactors**, never destructive rollback (`git reset --hard`,
  `git checkout --`, `git clean`) over a dirty worktree.
- **Temporary agent scripts go to `.agent/trash/`**, not `scripts/`.
- **Maintainers** update `.agent/docs/handoff/HANDOFF.md` + the matching
  `docs/runbooks/*.md` in the same session.
- **Never kill an agent turn.** `harness.restart` is ALLOWED and safe; the procedure
  lives ONCE in the built-in *Operating discipline* — do not restate it here
  (idle-safety in code: `core/restart.py`).
- **Reports to the operator** follow `docs/REPORTING.md`.

## Closing a turn — be concise, and name the inefficiency you saw

- Lead with the verdict: **DONE** or **NOT DONE** on the FIRST line, then the few
  numbers that prove it. Cut narration, keep the evidence.
- Name the wasted work: a repeated tool call, a bad argument, a wrong path, a retry
  that bought nothing. The operator pays the tokens.
- PROACTIVELY report every inefficiency you noticed in the CODEBASE while working —
  a duplicated source of truth, a stale cache, an unenforced rule, a silent failure,
  a test that cannot catch its own regression — and propose the concrete fix.
  A finding with a proposed fix IS a deliverable, not an aside.
- Never hide a defect you saw and did not fix: name it, say why out of scope,
  leave it as an explicit open item.
- Token efficiency is part of the job: one measured call beats three guesses;
  never re-run a command whose result you already hold.

## Parallel work — one worktree per unit of work

- TWO OR MORE independent parts: run them IN PARALLEL, each in its own agent and
  its own linked git worktree (`git worktree add <path> -b <branch> <base>`),
  never one after another.
- `<base>` is the checkout's OWN integration branch — READ it
  (`git rev-parse --abbrev-ref HEAD`) or take it from the project config; never
  hardcode another repository's branch name.
- Every worker brief demands: linked worktree, COMMIT the delta there, state branch
  name + commit id in the reply. Prose is not a deliverable.
- The integrator verifies the COMMIT, not the message
  (`git merge-base --is-ancestor <sha> <base>`), and lands it ONE branch at a time with
  `evolve{action:'merge', name:<n>}` — the tool is the ONLY writer of the integration
  checkout, never mid-flight of another writer. A hand-run `git merge` on the shared
  checkout is REFUSED by `scripts/hooks/guard_git.py` (exit 126) BY DESIGN: the guard
  and this line must agree, so the tool is the way.
- MECHANICS (worktrees, conflicts, prune, merge loop) live in the `gitevolve`
  skill, the single source; this section states only the parallelism duty.

## Source layout — by runtime role, not by subject

New module by ROLE ("who may import it, what can start it?"):

1. **Imported by the running app** → owning package: `agent/`, `core/`, `tools/`,
   `memory/`, `model/`, `plan/`, `orchestrate/`, `evolve/`, `orbit/`, `research/`,
   `interop/`, `util/`.
2. **Pure, no app imports, CLI-only** → `src/longrun/harness/checks/`
   (`core/forge.py` is the only adapter).
3. **Spawns a process or spends tokens** → `src/longrun/harness/execution/` (gated).

No new top-level package; no round/paper names in paths; a tests-only module
belongs in `checks/` (or it is dead). A move updates importers, `core/forge.py`,
tests and docs in the same commit.

## Agent skills

Work is tracked as local markdown under `.scratch/<feature>/` (`spec.md` +
`issues/<NN>-<slug>.md`, see `docs/agents/issue-tracker.md`); domain docs are one
`GLOSSARY.md` + `docs/adr/` (see `docs/agents/domain.md`).
