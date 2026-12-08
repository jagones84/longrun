# AGENTS.md — start here (Longrun)

Orientation for an AI agent (or human) landing in this repo. `.agent/` is the
maintainer's local working memory (gitignored, development checkout only); everything
below is tracked and present in every clone.

This file is the harness's GLOBAL default rule set: it applies to EVERY project, not
only to this checkout. The user's own general rules are `Global_rules.md` in
`~/.longrun/config/` (optional, absent by default); project rules live only in
`<workspace>/.longrun/rules/*.md`.

## Read order (do not skip)

1. **`GLOSSARY.md`** — the project vocabulary; it stops `job`/`run`/`turn` from drifting.
2. **`docs/adr/`** — hard-to-reverse decisions and the rejected alternative; surface a
   conflict instead of re-litigating it silently.
3. **`docs/ARCHITECTURE.md`** and **`docs/CLI.md`** — how the system is wired.
4. **`docs/TESTING-PLAYBOOK.md`** — the mindset for testing the harness live.
5. **`CONTRIBUTING.md`** + **`CODING_STANDARDS.md`** — the gate and the standards.
6. **`docs/RESEARCH-frontier-harnesses-2026.md`** — the research base.

## The 60-second mental model

- Stdlib-only Python **agent harness** (`src/longrun/`), HTTP on `:8790`, SPA at
  `webui/index.html`, optional Orbit deck at `src/longrun/orbit/`.
- **Five levels**: `Team (TN) → Job (JN) → Subjob (JN.k) → Agent (AX) → Todo (AX.nY)`.
  An **agent IS a session** (`agent["session"] == sid`). A **job** runs a read-only
  coordinator PLAN + workers in dependency waves; an in-chat `batch` is a **Session Job
  (SJ<n>)** that lives in the session's ledger and dies with the chat.
- **Everything is gated** behind `Authorization: Bearer <token>` (or `?token=`); the
  token lives in the service `EnvironmentFile`, never in the repo.
- State is files under `data/` (sessions, graphs, runs, edits, events.db, jobs,
  session_jobs).
- The **harness is the model's secretary**: it injects synthetic `nudge` / `observation` /
  `continue` turns, persisted so the chat rebuilds them on reload.

## The commands that matter

```bash
bash scripts/check.sh     # syntax + lint + types, ratcheted — after every edit
bash tests/battery.sh     # full deterministic gate; trust its reported count
```

`check.sh` is a **ratchet**: it fails when a count *increases*, so a new unused import,
undefined name or type slip is caught in seconds (`pyproject.toml` owns the rules).

## Non-negotiables

- **Skills are local-only** under `skills/` (gitignored, dev checkout only); the single
  tracked exception is `skills/core/repo-orientation`.
- **No secrets in the repo.** `.env.template` is the only tracked env file.
- **Evidence over belief.** A claim needs a number (test count, HTTP status, file field).
- **`ast.parse` after any scripted patch**; never overwrite unrelated user changes.
- **A CLI route is declared once** in `core/forge.py` `ROUTES` (handlers call
  `req(*_route("name"))`); `2bbf257b95b4`/`8fbc41737ef0` hold you to it, adding a command adds its route.
- **Checkpoint large refactors**, never destructive rollback (`git reset --hard`,
  `git checkout --`, `git clean`) over a dirty worktree.
- **Temporary agent scripts go to `.agent/trash/`**, not `scripts/`.
- **Maintainers** update `.agent/docs/handoff/HANDOFF.md` + the matching
  `docs/runbooks/*.md` in the same session (`.agent/docs/reference/MAINTENANCE.md`;
  spec index `.agent/docs/tech-spec/SPEC-INDEX.md`).
- **Never kill an agent turn.** `harness.restart` is ALLOWED and safe; the COMPLETE
  restart procedure lives ONCE in the built-in *Operating discipline* — do not restate it
  here (two copies drift). Idle-safety in code: `core/restart.py`; runbook `docs/OPERATIONS.md`.
- **Reports to the operator** (proposals, rankings, diagrams) follow `docs/REPORTING.md`.

## Closing a turn — be concise, and name the inefficiency you saw

- Lead with the verdict: **DONE** or **NOT DONE** on the FIRST line, then the few
  numbers that prove it. A human in a hurry must know from line one whether it is
  finished. Cut narration, keep the evidence.
- Name the wasted work: a repeated tool call, a bad argument, a wrong path, a retry
  that bought nothing. The operator pays the tokens, so the cost of the mistakes is
  part of the report.
- PROACTIVELY report every inefficiency you noticed in the CODEBASE while working —
  a duplicated source of truth, a cache that can go stale, a rule no one enforces, a
  silent failure, a test that cannot catch its own regression — and propose the
  concrete fix. A finding with a proposed fix IS a deliverable, not an aside.
- Never hide a defect you saw and did not fix: name it, say why it was out of scope,
  and leave it as an explicit open item.
- Token efficiency is part of the job, not an optimisation: one measured call beats
  three guesses, and a command whose result you already hold is never run twice.

## Parallel work — one worktree per unit of work

- When a request contains TWO OR MORE parts that do not depend on each other, run them
  IN PARALLEL, each in its own agent and its own linked git worktree
  (`git worktree add <path> -b <branch> <base>`), never one after another. Serialising
  independent parts wastes the operator's wall clock.
- `<base>` is the checkout's OWN integration branch — READ it with
  `git rev-parse --abbrev-ref HEAD`, or the branch the project's own config names; never
  hardcode a branch name from another repository.
- Every brief you hand to a worker demands: work in a linked worktree, COMMIT the delta on
  that branch, and state the branch name and commit id in the reply. Prose is not a
  deliverable.
- The integrator verifies the COMMIT, not the message
  (`git merge-base --is-ancestor <sha> <base>`), and merges ONE branch at a time with
  `git merge --no-ff` from the shared checkout, never while another writer is mid-flight
  in it.
- Do NOT point at the MECHANICS: worktrees, conflicts, prune and the merge loop are the
  `gitevolve` skill, which is the single source. This section states only the parallelism
  duty.

## Source layout — by runtime role, not by subject

Place a new module by its ROLE ("who may import it, and what can start it?"), in order:

1. **Imported by the running app** → the owning package: `agent/`, `core/`, `tools/`,
   `memory/`, `model/`, `plan/`, `orchestrate/`, `evolve/`, `orbit/`, `research/`,
   `interop/`, `util/`.
2. **Pure, no app imports, CLI-only** → `src/longrun/harness/checks/` (report-only;
   `core/forge.py` is the only adapter).
3. **Spawns a process or spends tokens** → `src/longrun/harness/execution/` (gated).

No new top-level package; no round/paper names in paths; a module only tests import
belongs in `checks/` (or it is dead). A move updates every importer, `core/forge.py`,
tests and docs in the same commit (proven by `4362bab17038` + `python3 forge.py harness` + battery).

## Agent skills

Work is tracked as local markdown under `.scratch/<feature>/` (`spec.md` +
`issues/<NN>-<slug>.md`, see `docs/agents/issue-tracker.md`); domain docs are one
`GLOSSARY.md` + `docs/adr/` (see `docs/agents/domain.md`).
