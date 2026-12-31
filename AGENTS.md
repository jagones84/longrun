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
   **`docs/CONFORMANCE-AGENTIC-MAP.md`** — which industry agentic-AI concepts
   this harness implements, where, and what is honestly missing.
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
- **Maintainers** update `.agent/docs/handoff/HANDOFF.md` in the same session.
  Update/restart procedure: `docs/UPDATING.md` (canonical; there is no
  `docs/runbooks/` tree).
- **Never kill an agent turn.** `harness.restart` is ALLOWED and safe; the procedure
  lives ONCE in the built-in *Operating discipline* — do not restate it here
  (idle-safety in code: `core/restart.py`).
- **Reports to the operator** follow `docs/REPORTING.md`.

## Closing a turn — verdict first, then evidence

- **DONE** or **NOT DONE** on the FIRST line, then the few numbers that prove
  it. Cut narration, keep the evidence. (The full closing format lives in the
  built-in *Operating discipline* — do not restate it here.)
- Name the wasted work: a repeated tool call, a bad argument, a wrong path, a retry
  that bought nothing. The operator pays the tokens.
- PROACTIVELY report every inefficiency you noticed in the CODEBASE while working —
  a duplicated source of truth, a stale cache, an unenforced rule, a silent failure —
  and APPLY its fix in the same turn (evolve/delegate/autodebug), cited by
  branch/commit/entry: a finding is APPLIED in the same turn, and prose-only
  proposals are forbidden as a closing deliverable. If genuinely blocked or
  operator-only, say plainly NOT applied, why, and what was filed instead.
- Never hide a defect you saw and did not fix: name it, say why out of scope,
  leave it as an explicit open item.

## Parallel work — one worktree per unit of work

- TWO OR MORE independent parts: run them IN PARALLEL, each in its own agent and
  its own linked git worktree, never one after another. `<base>` is the checkout's
  OWN integration branch — READ it, never assume another repository's name.
- Every worker brief demands a linked worktree, the delta COMMITTED there on its
  branch, and the branch name + commit id in the reply — test inside the worktree BEFORE commit
  (never commit-then-test); deep diagnosis/isolation before fix
  (reproduce first, `debug` skill). Prose is not a deliverable:
  the integrator verifies the COMMIT, not the message, and lands it ONE branch at a
  time with `evolve{action:'merge', name:<n>}` — the tool is the ONLY writer of the
  integration checkout. A hand-run merge there is REFUSED by
  `scripts/hooks/guard_git.py` (exit 126) BY DESIGN.
- MECHANICS (worktrees, conflicts, prune, the merge loop) are the mandatory
  `gitevolve` skill, the SINGLE source. This section states only the parallelism duty.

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
