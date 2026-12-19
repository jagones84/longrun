# Longrun Architecture

<!-- arch-stamp: commit=b9642977 date=2026-12-19 -->

*Living map. The code is the source of truth; this is the map. Update it in the
same commit as any structural change (freshness rule, 2026-10-25). This file is
ALSO the technical specification: no separate `TECHNICAL*`/`SPEC*` document
exists, so spec and architecture are stamped and refreshed together by the one
mechanism — skill `architecture-docs`, drift measured by
`scripts/arch_staleness.py` (threshold in `config/docs.yaml`).* The component
diagram under [`diagrams/`](diagrams/architecture.svg) is the visual half of this
page and is generated from a checked spec, so the two cannot drift apart.*

Longrun is a **Python agent harness using stdlib plus PyYAML**. It drives one LLM with disciplined
context and a real tool loop, then composes that harness into **meta-agents organised in
teams**. It serves a single-page WebUI (the `index.html` shell plus static modules
under `webui/assets/` — the SPA script is split into ordered domain modules
under `webui/assets/app/`, native `type="module"` scripts with explicit
import/export), a mission-control deck (Orbit), a CLI and a
mobile-ready HTTP API — all from one process on `:8790`.

![Longrun architecture](diagrams/architecture.svg)

The diagram is the component view: what exists, and what actually moves between
the blocks. Two facts it deliberately leaves out, because they are properties of
the process rather than of a component:

- **One process, four clients.** `server.py` serves the WebUI, the Orbit deck,
  the CLI and the mobile client on `:8790` (HTTP) and `:8791` (HTTPS). The event
  feed is a second SSE channel with monotonic ids and a replay backlog.
- **One outbound contract.** Every provider call is OpenAI-compatible and
  streamed — `llama.cpp` and vLLM locally, OpenRouter / DeepSeek / OpenAI /
  Anthropic / Google over the network.

## Contents

- The object model (five levels)
- A team job, end to end
- Request / turn lifecycle (one chat turn)
- Components (`src/longrun/`, organised in subpackages)
- Harness evidence workflow
- Retrieval, and its second stage
- Web search, and how a turn shows its work (2026-11-16)
- Newest online papers (round 163, 2026-11-20)
- Newest online papers (round 164, 2026-11-22)
- Newest online papers (round 165, 2026-11-22)
- Newest online papers (round 166, 2026-11-22)
- Newest online papers (round 167, 2026-11-22)
- Newest online papers (round 171, 2026-11-26)
- Data stores (the data home — `~/.longrun/data`, never the checkout)
- WebUI ↔ config sync (the 100% contract, 2026-12-11)
- Safety model
- Interfaces
- Diagrams
- Entry points
- Complete module inventory

## The object model (five levels)

The whole product is one hierarchy, from a business aim to a checklist item:

```
Team  TN      a symbol + a roster (owns its members)
 └ Job     JN      an aim given to a coordinator
    └ Subjob JN.k   one assignment, bound to ONE agent, with dependencies
       └ Agent  AX   IS a session — its own harness, tools, skills, memory, chat
          └ SJ SJ<n>[.k]  in-session subagents, dependency-ordered (die with the session)
          └ Todo AX.nY  a step, closable only with evidence
```

Membership is owned by the **team** (`teams.py`); `agents.py` only reads it, so the two
stores can never drift. Todo ids are `AX.nY` — the `T` namespace belongs to teams.

### Team jobs vs Session Jobs (the two "job" words)

| | Team job `J<n>` | Session Job `SJ<n>` |
|---|---|---|
| What | durable work between agents of a team | a `batch` of subagents inside ONE chat |
| Store | `data/jobs.json`, `/api/jobs` | `data/session_jobs/<sid>.json`, `/api/sessions/<sid>/sj` |
| Executor | coordinator + team, dependency waves in each agent's own session | `subagent.spawn` children of the current session |
| Lifecycle | survives restarts; deleted explicitly | read-only, never dispatched; dies with the session, `/clear` or delete |
| Panel | Jobs panel (team section) | Jobs panel (in-chat subagents section, session scope only) |

They share only the pure graph helpers (`util/dag.py`); no code path moves an SJ into
`jobs.json` or a J into a session ledger.

### Subagent delegation (one child, or one Session Job)

Two shapes over one layer (`agent/subagent.py`, `agent/session_jobs.py`):

| | one child (`{"action":"subagent"}`) | many (`batch` with subagent items) |
|---|---|---|
| object | a durable child run | ONE Session Job `SJ<n>` holding `SJ<n>.<k>` subjobs |
| order | the parent waits (`collect`) | `deps` waves; a started subjob receives `## Input from dependencies` |
| store | purged with its parent session | `<data>/session_jobs/<sid>.json`, deleted with the session |
| caps | `max_parallel`, `max_per_run`, `max_steps` (`config/subagents.yaml`) | the same caps per subjob, at most `MAX_SUBJOBS` (32) subjobs |

Both caps read `0` the same way — **0 = no cap** — and every reader obeys it:
`subagent.spawn` tests `if cap and running_count() >= cap`, `session_jobs.run`
skips its wave bound, and INV-7 accepts `0` for both. A cap below 1 is still not
satisfiable and stays a violation.

A child is a FRESH run — own transcript and plan, no memory of the parent's chat — that
inherits the harness (tools, approvals, sandbox) and NOT the authority: the effective tool
scope is the INTERSECTION of the chain's grants (`bind_authority`), a role with no `tools`
key is unrestricted, and an unknown grant on a subagent parent refuses the spawn
(fail-closed). `registry.in_scope("subagent", …)` decides whether a role may delegate at
all; nesting stops at `config/tools.yaml` ▸ `runtime.subagent_max_depth`.

An SJ is never dispatched and never leaves its chat (`self.sj`,
`GET /api/sessions/<sid>/sj`, `describe()` are read-only). `create()` refuses a malformed
plan (no subjob, more than 32, duplicate label, unknown dep, cycle) and the ledger dies
with the session (`delete(sid)` in `stores.purge_session_artifacts`). One LEVEL only: no
SJ inside an SJ. The obligations are in `.longrun/rules/Subagent_rules.md`.

### Todo lifecycle (the checklist item)

```
todo ──▶ doing ──▶ done        done needs EVIDENCE (a claim is kept but marked)
  │        │
  │        └──▶ todo           a turn ended: nothing is "running" any more (ccc7b4cd2475)
  ├──▶ blocked                 still open; carries what it waits for
  ├──▶ cancelled               closed, no reason required (a silent close)
  └──▶ superseded              closed, and WHY is required (a vague "still open" is refused)
```

At most ONE step is `doing` at a time. A **plan** is not an object, it is a SCOPE: a
number per session, tagged on every node, so the transcript's cards keep resolving
their ids forever. The model reads the CURRENT plan only (`render_todos`), which is
why a step left in history is invisible to it — `carry` moves such a step forward
(same id, deps into the abandoned plan pruned), `drop-plan` / `drop-old-plans` delete
history for real, and the current plan is never droppable. The panel derives a plan's
state from its nodes (`n done` / `n open`): it is never stored twice.

## A team job, end to end

1. `POST /api/jobs {aim, assignee}` — the assignee is the coordinator; its team is the
   assignee plus its direct reports.
2. `POST /api/jobs/<id>/dispatch` runs the job in the background:
   - **PLAN turn** — the coordinator decomposes the aim. This turn is **plan-only and
     read-only**: a tight tool budget, no completion loop, and only `fs.read` / `skills`
     / `memory` / `self` may run. It records the plan and stops; it cannot do the work.
   - `parse_plan_deps` reads the declared `(after AX)` edges; `plan_subjobs` turns the
     plan into numbered subjobs with deps; the delegation is written into **both** chats.
   - **Worker waves** — `waves()` topologically orders the subjobs; each worker runs a
     full harness turn and reports with `STATUS: DONE` / `STATUS: BLOCKED: <why>`.
   - **SYNTHESIS turn** — the coordinator receives the team report (unfinished subjobs
     are explicitly flagged) and produces the final deliverable.
3. Bounded retry: a BLOCKED subjob is retried a bounded number of times, then marked
   **failed**; the job becomes **partial** and the failure is surfaced, never hidden.
4. **Who assigned it, who is told.** A job records `assigned_by` (an agent that handed
   it over) next to `agents` (the agents it is assigned TO). When the job reaches a
   terminal state, ONE notice goes back to that agent through `util.inbox.deliver` —
   the single rule `sessions.send` also uses: **steer** when the agent is in a turn
   (queued into the running turn, drained at its next loop boundary — this is NOT
   the msg-box queue, which waits for the next turn), a **real turn** when it is
   idle. The job record stays the source of truth; the notice names it and `job.get`
   still answers in full. Delivery is recorded in `notified` (one attempt, never a
   second copy), including the delivery `mode` (`steer` vs `turn`) so the chat can
   show HOW the reply arrived. A delegator that needs the answer inside its own
   turn does NOT poll: `dispatch` with `"wait":true` (bounded, fail-fast on a busy
   teammate) or one bounded `job.wait` call (store reads only, no model
   round-trips; `state=waiting` on timeout, never an error).
5. **A dispatch is a run-mode job.** The `dispatch` harness action (a teammate turn)
   creates a one-worker job with `assigned_by` = the dispatcher and returns its id in
   the same second, so the delegating turn never parks behind the teammate; the reply
   arrives as the completion notice above. `{"action":"dispatch",…,"wait":true}` keeps
   the inline turn (and fails fast on a busy teammate). `chat_stream_gen` runs each
   turn in its own worker thread, which owns the per-session turn lock — callers pump
   the stream, and a worker identifies its own reply by the user message it wrote
   (`meta.subjob` / `meta.sender`), never by a message count taken before the lock.
   A restart (`reconcile`) **re-arms** a running job: `status` goes back to a
   dispatchable state, its still-`running` runs and subjobs go back to `pending`,
   a `resumed_after_restart` marker records it honestly, and the job is dispatched
   again through the normal path (a blocker that is only re-armed keeps its
   dependents `blocked`). A job that ended for a real reason is never re-armed, and
   a job this process already re-armed is skipped — the sweep is idempotent within
   a process (there is no cross-restart attempt cap: a job that kills the process
   is re-armed on every boot). A job whose blockers have genuinely failed is not
   dispatched: `wake()` fails it with `dependency failed`. The job owns its
   workers' next turn, so their stale `data/turnstate/<sid>.json` checkpoint is
   dropped (best-effort) before boot's `inflight.recover()` runs: one delivery per
   interruption, never two.
6. **Delegation full control — any delegator, any depth.** Every dispatched agent is
   addressable by NAME / A-id / session id through the ONE `sessions` control surface,
   so a coordinator can steer, re-aim and stop its delegates without a second owner:
   - `sessions.send` — **steer** a running peer (queued into its turn at the next
     boundary — steering needs NO prior stop: a steer redirects, only `stop`
     halts) or message an idle one (a real turn). The soft channel. `sessions.wait`
     reads the reply back afterwards by `message_id`.
   - `sessions.goal` `{objective}` — hand the delegate a **durable objective**: it
     delivers `/goal <objective>` into that session, so its next turn runs the SAME
     evidence-backed goal loop the operator's `/goal` starts (not a one-shot answer).
   - `sessions.stop` — **hard abort** the delegate now: its in-flight chat turn AND
     every background run it owns (`steering.push_abort(reason="delegate_stop")` +
     `abort_all_runs(only_session=)`).
   The abort inbox carries its CAUSE (`steering.push_abort(sid, reason)`) because a turn
   must not accuse the operator of a stop he never made: `agent._abort_label` renders
   `⏹ Interrupted by the user.` only for `stop`/`stop_all`/unknown, and names the real
   cause otherwise (`client_gone`, `session_delete`, `session_clear`, `telegram_stop`,
   `delegate_stop`). `clear_abort` drops the cause with the flag, so no later turn
   inherits a stale accusation.
   The permission model is the reporting line (never upward or sideways): `send`/`goal`
   use the message rule (`_may_message`), `stop` uses the manage rule (`_may_manage`);
   the Architect and a team's top leader are the only ones reaching beyond their own
   line. `graph` (author + `job.create`/`dispatch`) and `subagent.spawn` materialise
   agents into this same address space — no separate stop/steer engine exists.
   Every delegation verb reports the same delivery contract (mode + session/job
   handle + how to monitor: `job.get` / `sessions.read`, wait via `job.wait` /
   `sessions.wait` / `wait:true`) — `graph.dispatch` runs on the same jobs engine
   as `dispatch`, `sessions.send`/`goal`/`job.wait` on the same inbox rule.
   **Reset before delegate (2026-12-17).** A coordinator's `## Your team` block
   (`model.prompt._provider_role`) carries the RESET BEFORE DELEGATE rule: first
   call to a teammate's session or an unrelated topic → `sessions.reset` it first;
   a large session → `sessions.peek` first (todos + justifications only, never the
   full transcript) then reset / compact / nothing; same topic → launch as-is. The
   rule lives in the PROMPT only (no code gate); the `agentcall.launch` description
   points at it instead of restating it.
   **`job.*` is a BASELINE tool (2026-12-19).** Every session may call it, like
   `agentcall.*` — `check_delegation` passes for a leaf, a plain chat and an unknown
   session too, and `access_class` reports `everyone` (the Tools panel reads that).
   A coordinator's CASCADE scope is NOT relaxed: `coordinator_scope` still fences it
   to its own subtree. What changed is the caller with NO subtree of its own (a leaf
   agent, a plain chat): at the job gate (`job_scope()`) it is no longer fenced to an
   empty scope and reaches the org. `delegate.status` stays coordinator-gated.

## Request / turn lifecycle (one chat turn)

`assemble_turn` builds the exact prompt (system sections + compacted transcript +
message); the tool CALL CONTRACT and the discovery RECIPE (`self.tools {query|tool}`,
plus `scope:"all"` for one search over tools + MCP + skills + plugins) ride in the
prompt instead of a registry dump, and skills are found with `skills.search`
(lexical, blended with a semantic cosine when the embedding backend is warm). The provider
is called over an OpenAI-compatible stream; the model may answer **or** emit a
harness action (`tool`, `todo.write`, `todo.update`, `todo.replan`, `subagent`).
Tool calls go through the **approval gate** and the **sandbox**; observations are
fed back. One rule decides what may live in the system prompt: **only text that does
not change between turns**. The two volatile blocks — the live task list
(`state_block`) and the memory index (`prompt.memory_block`) — ride the current user
message through `agent.user_turn_context`, and `httpapi.context_usage` calls the same
function so the meter measures what is sent. A stable prompt prefix is what lets the
provider reuse its cache, and it is also why the chat shows the `system` card only
when the prompt really changed (`publish_system_prompt`, digest stored on the session).
The history is therefore **append-only from the provider's point of view**: the exact
text a user turn was sent with is stored beside the display text (`wire`, read through
`context_engine.wire_content`), and the next turn rebuilds that message from it. Without
it every turn rewrote the history and the provider re-prefilled the whole transcript
(measured 2026-11-10: the first call of each turn was 100% uncached; after the fix a
turn reuses ~85% of the prompt it already processed).
The **completion loop** (`keepgoing.py`) applies ordinary turn limits to chat and
headless jobs. Explicit `/goal` has two gates: `taskgraph.goal_complete` says the
agent-authored plan is structurally evidence-backed; then the separate
`goal_verify` check decides whether the objective is actually complete. Every
enabled goal check must pass, and at least one independent authority must run:
the configured acceptance command and/or the goal judge (enabled by default).
An unavailable judge is UNKNOWN, never a pass. This is distinct from `verifier`
(per-edit rollback/tests) and `turn_verify` (one chat turn's request completeness).
An incomplete or unverifiable result is fed back as concrete missing evidence and
starts another detached goal turn (`httpapi.start_goal_turn`). The automatic retry
cap is `goal_verify.max_auto_rounds` (default 10); reaching it pauses the goal as
incomplete. **Inside a turn**, a plan that closes while the independent check did not
pass does not end the turn on the badge (2026-12-12): for up to
`runtime.goal_unverified_rounds` rounds (default 4, `0` restores the immediate stop)
the loop keeps working on the verifier's own gaps — injected into the prompt by
`agent._goal_block` and restated by `_goal_unverified_nudge` — and stops as
`goal_unverified` only once that bound is spent. The gap is a BOUND, never a success:
the cross-turn supervisor still stops and ASKS the operator (`continue_after_verification`
`ask:true`) instead of rescheduling. User Stop, a failed run, a blocker or a pending human decision also
pauses rather than records success. The goal remains a **durable object**
(`plan/goal.py`, `data/goals/<session>.json`) with one owner per fact: its record
owns the objective and lifecycle (`active|paused|completed`), the plan owns steps
and evidence, and only the goal verifier marks it completed. A pause refuses the
next `/goal` turn before spend (409); `POST /api/goal {action:"resume"}` resets
the retry cap and starts the same goal worker. A completed record remains in the
backend as history, but leaves the WebUI's Active-goal surface. A completed goal
whose plan later reopens becomes resumable again.

**A plan is never abandoned, and a turn cannot close on one** (2026-11-15). The
closing contract is one rule for every way a turn can end: `finish`, a prose
answer and a made-up "I am done" envelope all face the same close-todos forcing
(`_close_todos_text`) paid from the same budget (`_close_todo_max`), so the
explicit claim to be complete is not the cheapest way out. It is bounded — when
the budget is spent the turn ends — but the steps it could not close are written
ON the graph by `taskgraph.note_turn_end` (open ids + reason: `restart`, `finish`,
`user_pivot`, or the typed stop), and `carry_line` renders one line into the
always-on state block: *"still OPEN after the previous turn ended at … — restart.
They were NOT closed and are not forgotten."* Because the record is a file, it
survives compaction, a crash and a `systemctl restart`; `reconcile_orphan_turns`
writes it where the killed turn cannot (it also demotes `doing` back to `todo`),
and the first turn that closes every step clears it. Two exceptions keep the
hierarchy the operator asked for: the operator's OWN message outranks the plan
(a pivot turn answers without forced closure — the steps are carried, never
silently closed, and a plan can be re-written or `superseded` with a reason), and
a `[Harness restart]` continuation is **not** a pivot (`inflight.is_resume_text`),
because it is the same task resuming and must not inherit the stale-plan
exception. Locked by `4d619adfe668`.

**A run survives a restart, and its audit row says so** (2026-11-16). Operator: *"i want runs
survive restart — it's a tech spec prerequisite"*. The `runs` row belongs to the process that
opened it, so a restart ends that INSTANCE (and an old row must never be served as `running`
forever — measured 182 such rows, the oldest three weeks old): boot closes every row older than the
new process with `tracing.reconcile_orphans`, emitting `runs.reconciled`. The WORK is not in the
row — it is the `[Harness restart]` turn `inflight.recover` starts and the task graph file — so
when a session is actually continued, `tracing.mark_resumed()` turns its rows into **`resumed`**
and appends a `restart.resumed` span naming the session (`runs.resumed`); `interrupted` remains
only for a run the harness could NOT continue. Locked by `53f336afb55e`.

**The `harness → LLM` chat label is the wire** (2026-11-05). One chip exists per
message actually appended to the outgoing list, its body is that message verbatim
(role + `[harness] ` prefix), and a suppressed repeat is only a counter on the
message it repeats. Nothing the model never received is shown under that label, a
message withdrawn by the mid-turn trim takes its chip with it (`harness.drop` +
`stores.drop_inject`), and `sess["injects"]` records exactly the sends (no merge),
so live, reload and wire agree.

**A deliberate clear outranks any transcript snapshot taken before it** (86a5c67b3845,
2026-11-15). The running turn keeps `msgs` in memory and flushes it into
`sess["messages"]` at turn end — and on every tool card / inject, because those are
persisted live. `save_session` ([stores.py:390](../src/longrun/memory/stores.py#L390))
already merged that copy with the on-disk tail under a per-session lock, but a merge
cannot express a DELETION: a turn that had read the document BEFORE `sessions.reset`
wrote its copy back afterwards, so the wipe reported success and the transcript
returned (measured 2026-11-15 18:28:50: `session.cleared` fired, then 130 messages /
47 cards / 66 injects came back). Two facts now order the writes: `load_session`
stamps each copy with a non-persisted `_loaded_at`
([stores.py:72](../src/longrun/memory/stores.py#L72)),
and `clear_session` arms a per-session `_CLEARED_AT` tombstone **before** it writes
([stores.py:605](../src/longrun/memory/stores.py#L605)).
`save_session` drops `messages` / `tool_cards` / `injects` from any snapshot older
than the tombstone and marks it `_stale_after_clear` (sticky, so that same in-memory
turn cannot resurrect them with a later save); a snapshot loaded AFTER the clear
appends normally, both bookkeeping keys are stripped before `write_json`, and
`session.cleared` stays the one event the WebUI reacts to. The clear still
serialises with a FOREIGN session's turn (`_turn_lock`), but the session's OWN
turn passes `from_turn=True` and takes no lock: that turn is blocked waiting for
this very call, so a `batch` item on a pool worker deadlocked the session
(measured 2026-11-15 18:38: the turn froze after `approval.auto`), while the
tombstone and the save lock keep the write safe. `86a5c67b3845` pins the whole order
(9/9), `3323a2e5a10b` the lock rule (9/9); `66fe636d3976` (reset), `09ca5f8f0c75` (merge) and `4d496cc30e26`
(deliberate truncate) stay green.

**A session is interviewable without reading its transcript** (J16.1; `memory/lifecycle.py`).
The session DOCUMENT carries a `lifecycle` block stamped by `save_session`
(best-effort, never blocks a save): `status` (running/idle from the turn
registration), the in-flight `turn`, the durable `goal` summary (objective,
status, plan counters, independent-check verdict and what is missing), the
`todos` counters over the session's own task graph, and `end` — a TYPED
correct-end identifier (`goal_reached`, `goal_unverified`, `incomplete`,
`budget`, `user_stop`, `model_error`, `blocked`, `no_progress`, `running`,
`idle`) derived by `lifecycle.end_class` from the run ledger's last row. The
`sessions` namespace reads it: `sessions.lifecycle {session}` returns the block
in one call, `sessions.peek` carries the same block in its envelope beside the
ledger text (whose bytes other pins assert), and the list row appends `end=…`,
so a coordinator in ANOTHER session can tell whether a goal is done and how the
last turn ended from the session object alone — no transcript read, and the
permission gate is the same `_may_message(…, "read")` as peek. The identifier
is a CLOSED set (an unknown stop becomes `other`) and a goal verdict outranks a
generic error outcome; the probe is total (malformed stored data answers an idle
snapshot rather than raising). The list row's value is computed LIVE by
`lifecycle.live_row` (`list_sessions` overrides the cached row), because the row
cache is keyed by file mtime while a turn records its ledger row AFTER the last
`save_session`.

**A model-call failure is never the abrupt end of a run** (J16.1; `agent.py`).
A provider/model exception in the loop retries a BOUNDED number of times
(`runtime.model_error_retries`, default 2 — config in `config/tools.yaml`, a
field in the WebUI runtime settings and a mirror in `plan/keepgoing.py`) and is
disposition-aware: the retry disposition comes from the ONE classifier
(`rllm.classify_retry`), so a quota/fatal/budget failure is not retried. Every
failed round publishes `model.error` (call, classified `code`, reason,
`attempt` N `of` cap, and whether it retried); when the retries are spent the
turn closes with the PRECISE cause as its reply and `stop_reason="model_error"`
in the run ledger (`STOP_LABEL` in the WebUI and the Telegram renderer carry the
label), leaving the goal active and the session resumable. The loop's action
lanes (`todo.write`, `todo.update`, `todo.replan`, `subagent`, `goal`, `batch`)
are guarded the same way: a raised lane failure becomes a typed `lane.error`
event plus an observation the model can act on, and the turn continues.

**Every context budget is config** (2026-11-05). How much of the harness's own text
reaches the model — the 6000-char verbatim observation limit, the 200 000 render
ceiling, the 1500/600 offload preview, the per-turn reference caps, the prompt
skills/memory indexes, the rules block cap, the shell capture and `fs.read` default,
the sandbox output ceiling, the acceptance bounds and the step/iteration/wait budgets
— lives in `config/tools.yaml` → `context:` and the persistent-terminal pool
(max shells, idle reap, backlog) in → `shell:`; both are read through ONE resolver
(`model/context_limits.py`): explicit override → `LONGRUN_*` env var → config →
`DEFAULTS` (fallback only). Consumers bind it at import, so an edit needs a restart;
`d9ec5b4753bb` fails if a key loses its config row, if the loader drops the block, or if a
consumer drifts from it. The same budget applies on BOTH loops: the chat path and the
headless run (`api_v02._run_observation`) paste an observation verbatim up to
`tool_obs_limit` and offload the rest through the same `_offload_observation` owner, so
"one observation" has one size and one spill file wherever it is produced (2026-11-14).

**Three harness-engineering levers close the measured gaps** (2026-11-22, round 168).
LangChain's harness-only run moved a fixed `gpt-5.2-codex` from 52.8% to 66.5% on
Terminal-Bench 2.0 (89 tasks) by changing three things the turn loop lacked.
`harness/env_card.py` gives a session's FIRST user turn an OBSERVED map of its workspace —
root, top-level dirs/files, and the project's own check from `workspace_check.detect`; one
scandir, bounded, silent without a workspace, and built by `user_turn_context` so the context
meter counts exactly what is sent. `harness/edit_loop.py` counts writes per FILE this turn and
returns a "step back" note at every 3rd write: a run that makes a DIFFERENT edit each time is
invisible to `_same_obs_n`, which only sees an identical call. `harness/time_budget.py`
announces 75% and 90% of the wall clock `keepgoing` already enforces but never told the model.
All three are deterministic, fail-open and pinned by `560aed398350` (32/32).

**Four read-only audit surfaces say whether the harness's own scaffolding still earns
its place** (lot H, 2026-11-07). None of them writes anything or adds a second ledger:
`memory.rules.audit()` reports contradictions, stale paths, duplicates and an
over-budget scope, naming file + line (`GET /api/rules`); `tools.registry.footprint()`
names the enabled tools never called in the window and the index characters they cost
(`GET /api/tools` + the MCP adapter); `skills.discovery()` names the never-opened
skills from the shared attribution ledger and probes reachability from plain-language
tasks with the same ranker the tool uses (`GET /api/skills`); `approvals.stats()` now
also carries the accept rate, the median time-to-decision and the per-tool
rubber-stamping. The Settings panels render those blocks from the same payloads — `Rules` shows the
doctor card only when it has findings, `Tools` a `🧾 N unused` button that expands to the names,
`Skills` a never-opened suffix — so the operator sees what the model sees. `benchmarks/ablation.py`
turns the last step into an experiment: two arms of ONE command that differ by exactly one file-backed
layer (`rules`, `skills`, `hooks`), executed by `run()` and compared by `compare()` over the two output
trees.

**Every other limit is config too** (2026-11-06). The third block, `config/tools.yaml`
→ `limits:`, holds the values that used to be `int(os.environ.get("LONGRUN_…", <literal>))`
in `src/`: router retries/backoff/timeouts, answer and compaction budgets, the repeat
guard, HTTP body/feed/stream, event retention, thread digests, the CORE memory cap,
the per-kind memory record budget (`memory_max_records`, 44cd44516e67 — the kinds the harness
writes bound themselves on every store, and `d9ec5b4753bb`'s rule applies to it too), the offload
budget (`offload_keep_files` / `offload_keep_days`, 725f250ea9e0 — one file per oversized tool
observation, bounded by its own writer and swept once per boot),
skill archive caps, graph orphan age, job retries, team slots, the held-out gate, TLS
and the edit-tool bounds (`fs_edit_max_edits`, `fs_edit_stale_guard`). Same resolver,
same precedence, same restart contract; `d9ec5b4753bb` pins completeness, loader whitelist,
binding and the absence of any surviving literal.

**And the retrieval/index tuning** (2026-12-18, `97d44dc8`, operator: *"NO HARDCODE EVERYWHERE FIX ANY
HARDCODE .. shall be synced real time with config files"*). `config/index.yaml` now carries every
number the knowledge base decides with — auto-route preview/coverage/margin, lexical and semantic
candidate windows, bm25 field weights, `read_source` caps, the `knowledge` tool's caps,
`embed_timeout_s`, `codeindex_fresh_window_s`, the background-index timings — read LIVE on each call
(`indexcfg.tuning/tuning_int/tuning_float` over a cacheless `load_config()`), edited from the generated
Settings ▸ Knowledge ▸ *Retrieval tuning* card. `context_limits._BOUND` was extended to the modules that
had frozen a `tools.yaml` limit at import (`rllm` router retries/backoff/timeouts, `context_engine`
budgets, `memory.CORE_MAX`, `taskgraph.GRAPH_ORPHAN_DAYS`), so a Settings save rebinds them instead of
waiting for a restart. The cost-ledger retention is ONE key (`limits.cost_retention_days`) for both
`model/costs.py` and `memory/costlog.py`, which each carried the same `RETENTION_DAYS = 30` before.

**`fs.edit` is a patch tool, not a rewrite** (2026-11-06). It replaces EXACT text and
refuses a missing or ambiguous match; `edits: [{search, replace}]` applies a batch
all-or-nothing, `start_line`/`end_line` confine the match to a line window of the
current file (so a huge file is patched without restating it), `dry_run` validates
without writing, and the Claude-Code stale guard refuses an edit or an overwrite on a
file whose mtime/size moved after `fs.read` (`force=true` overrides). The write itself
is atomic (`util/fswrite.write_text`) and keeps the file mode; a non-UTF-8 target is
refused rather than silently re-encoded. `019b6c97af12` pins all of it.

### Bounded nudges (2026-11-16)

The turn loop may inject a harness→LLM nudge, but never without a per-turn ceiling: an EMPTY model
message earns at most **two** retries, then at most **one** `CONTINUE` park, then the turn closes
with `chat.error` naming the real count (`_empty_total`). The old `_empty_streak` alone was not a
bound — the park and any non-empty-but-useless reply reset it, and one measured turn produced six
identical retries (session `b7329cccf94c`, 22:21:29–22:21:53). A **stale plan** (`_user_pivot`)
only earns a continuation when the turn actually ran a tool: a one-line request answered with zero
tools stops as `user_pivot` instead of being dragged into a pivot round (measured: "Reply with
exactly: OK" plus seven open steps produced a second retry chain).

A **reasoning-only** reply (long chain-of-thought, no content, no tool call) or an **output-limit**
reply (`finish_reason=length`) is answered in two visible steps before any model switch: the first
failure names the mode, the reasoning tokens and the envelope (`reasoning.max_tokens`) and asks the
SAME model to think less; only a second failure names the failover and advances past that model. A
completely **blank** reply (no answer, no reasoning) has its own message. Each failed attempt is
persisted as a `model.attempt` card — UI-only (`tool_cards`, never `messages`, so it is displayed
live and after a reload but never re-sent) — carrying the model, the mode and the reasoning it
produced; a turn that still ends `empty_reply` gets one forced answer, not three.

### Diagnosing a failed turn — the trace tree (HD-2, 2026-11-14)

A turn persists everything a post-mortem needs — one card per tool call (`ok`, `error`,
`exit_code`, `node`, `after`) and the plan's steps as graph nodes — but the only reader was
`_render_transcript`, a flat ordered log: "why did this turn go wrong" was answered by reading
and guessing. `util/runtree.py` is the read model over those stores, and
`GET /api/sessions/<id>/trace-tree` (`python3 forge.py sessions tree ID`) serves it.

- **STAGE → STEP.** One stage per plan node that actually executed a tool call; its steps in
  execution order (`ts`, then `after` — the same keys the transcript sorts by, so the two
  readers never disagree). A plan node with no tool call is NOT an empty stage, and the two
  facts it can be are kept apart (round 64, from arXiv:2611.21407's artifact check — "a scorer
  that reads exit status credits work that was never written"): a node whose status is
  `done`/`completed` is a **claim** (`claimed`, with one `claim_note` line — measured 2026-11-18,
  528 of 912 live planned nodes), while a node with no call and no done status is simply
  **open**. Neither is judged; a claim may legitimately have been answered by the final reply.
- **A deleted todo does not delete evidence.** A card naming a node the graph no longer has (a
  replan replaced it) keeps its own `orphan` stage.
- **The onset verdict.** `onset` is the FIRST failed step — a bad `ok` OR a non-zero
  `exit_code` — with the stage it belongs to, whether a later success of the same tool in the
  same stage followed it (a signal, NOT a verified recovery of the original operation), and how
  many times that tool was retried. `verdict` is one operator-readable line; it is empty when
  nothing failed, never an invented cause.
- **One failure vocabulary.** The class comes from `skills_miner.error_class` (public since this
  change), the same normalizer the miner ranks failures by — the tree and `failure_candidates`
  cannot name the same failure two ways.
- **A retry is a reliability signal.** `skills_miner.session_failures` counts a failure class that
  comes back in the same shape within the next three tool calls (`retry_signal`, one severity step
  at ≥3 retries and ≥34 %, never past `error` and never against a `gate` refusal). This is the
  register's question (a class re-hit in place); the trace tree's onset `retries` is a different one
  (calls of the same tool after the first failure), so the two numbers are not compared.
- **Read-only.** No store is written and no model is called, so it is safe to ask about a
  session that is running right now. It is not causal attribution: that is HD-1, and this tree
  is its precondition.


## Components (`src/longrun/`, organised in subpackages)

| Subpackage | Modules |
|---|---|
| `core/` | `server.py`, `api_v02.py`, `httpapi.py`, `sse.py`, `events.py`, `repogit.py` (the **Source Control** panel backend — the only git reader/writer: status with counts, one file's side-by-side diff with long unchanged runs collapsed to ONE skip row, the history window, stage/unstage/discard/commit/amend, branch list/switch, fetch/pull/push and tags; every browser path is confined to the repository root), `forge.py`, `settings.py`, `diagnostics.py`, `configfiles.py`, `sidebar_order.py`, `matrix.py`, `homemove.py`, `market.py` (catalogue: skills · MCP · plugins · connectors, digest-gated, origin persisted with each install), `market_sync.py` (bulk import of the official MCP Registry and ClawHub into `data/market/imported.json`, as one background job the page polls; live remote search + import-one; each entry keeps the publisher's `homepage` and a 1200-char description cut on a word boundary — the detail dialog reads it whole), `market_taxonomy.py` (the curated macro-area vocabulary in `config/market_taxonomy.yaml`: a deterministic keyword classifier applied at sync time, no model, no network), `commands.py` (the operator's own `/` commands), `slash.py` (the ONE `/` catalogue: built-ins, user commands, installed plugins and the documents folders, served by `GET /api/slash`), `connectors.py` (an MCP preset plus the key NAMES it needs), `telegram/` (the Telegram channel: `client.py` a stdlib Bot API client, `binding.py` the persisted state `data/telegram.json`, `slash.py` the SERVER-SIDE `/` interpreter, `channel.py` the long-poll listener that turns a DM into a turn on the dedicated session `telegram`) |
| `agent/` | `agent.py`, `agents.py`, `subagent.py`, `bridge.py`, `agency.py`, `swarm.py`, `session_jobs.py`, `architect.py`, `acceptance.py`, `trace_policy.py` |
| `orchestrate/` | `jobs.py`, `orchestration.py`, `teams.py`, `routines.py`, `roles.py` |
| `plan/` | `taskgraph.py`, `keepgoing.py`, `goal.py`, `difficulty.py`, `bestofn.py`, `prm.py`, `heldout.py`, `verify.py`, `commitment.py` (repair/replan/abandon by damage depth, arXiv:2611.19663), `docs.py` (the `/plan` and `/spec` markdown documents under `<workspace>/.longrun/documents/`, with the plan-mode gate) |
| `tools/` | `tools.py`, `registry.py` (publishes `TOOL_EFFECTS`: the declared effect, idempotency and read/write resources of a tool, consumed by `harness.effect_types`), `approvals.py`, `sandbox.py`, `hooks.py`, `edits.py`, `term.py`, `bgjobs.py` (detached shell jobs: start/status/stop/listing — the composer strip's background list), `diag.py`, `matrix_guard.py` |
| `model/` | `providers.py`, `routing.py`, `context_engine.py`, `prompt.py`, `runmetrics.py`, `otel_tracing.py`, `rllm.py`, `keys.py`, `costs.py`, `embed.py`, `compaction_config.py`, `structured.py`, `vision.py`, `decision.py`, `rerank.py`, `answer_cache.py` (46619e60cfbc: the gated semantic answer cache — OFF by default, content-addressed; a tool CALL is never cached, only a plain final answer) |
| `memory/` | `memory.py`, `anchors.py`, `skills.py`, `rules.py`, `checkpoints.py`, `stores.py`, `knowledge.py`, `codeindex.py`, `vectors.py`, `embedcfg.py`, `indexcfg.py`, `chunk.py`, `costlog.py`, `docio.py`, `autoidx.py`, `rewind.py`, `threads.py`, `sqlkit.py`, `rule_surface.py`, `read_boundary.py`, `conflict_surface.py`, `fact_ledger.py` (rounds 110–119: render order, epoch-validated reads, preserved disagreement, versioned facts) |
| `interop/` | `mcp.py` (the harness AS an MCP server: named `longrun_*` tools + a Cloudflare-style **Code Mode** facade `longrun_search`/`longrun_code`, switch `LONGRUN_MCP_CODEMODE` on\|only\|off), `mcp_client.py` (external MCP servers as `client__tool`), `mcp_server.py` (stdio), `mcp_codemode.py` (the facade: search + the typed SDK prelude + a sandboxed `run_code`), `acp.py` |
| `util/` | `osutil.py`, `paths.py`, `textkit.py`, `steering.py`, `tracing.py`, `runtree.py`, `voice.py`, `stt_worker.py` (the warm GPU whisper worker), `tts_voices.py` (the piper pack catalogue), `tts_worker.py` (the warm Coqui XTTS v2 reply worker — a child on the Coqui venv interpreter, results over a JSON-line pipe), `evals.py`, `meta.py`, `skills_miner.py`, `improve.py`, `dag.py`, `dataio.py`, `fswrite.py` |
| `integrations/` | `paperclip_adapter.py`, `paperclip_bot.py` (Paperclip team-chat adapter + bot) |
| `orbit/` | the **Control** deck at `/orbit`: `api.py`, `orchestrator.py`, `attention.py`, `decisions.py`, `registry.py`, `bay.py`, `web/orbit.html` |
| `research/` | `research.py`, `executor.py`, `researchcfg.py` (web-grounded research agent) |
| `tools/curation.py` | **live** reversible, agent-directed curation of this session's own tool results (ITER-01/R162, arXiv:2610.10590 §3.1–§3.2): `context.apply` archives each named card's payload and replaces its body with a note in place, the batch is validated whole so one bad target mutates nothing, and `context.recover` returns the archive as a NEW card without re-running the tool; only tool cards are selectable — user/system/assistant messages are not |
| `util/improve.py` | **live** reproduce-or-revert (ITER-01/R162, arXiv:2610.02616 §2.2/§4.4): a proposal that records an outcome change is approved only when it reproduced on a rerun, otherwise the row is stamped `reverted` to its parent; `failure_audit()` reports per-failure-mode approved/reverted/still-failing counts |
| `harness/` | `record.py`, `run_metrics.py` (8ac70acea94c: DERIVED per-run operational metrics — tool success rate, retry rate, distinct tools, cost per step — served at `GET /api/runs/<id>/metrics`; nothing stored), `contrast.py`, `library.py`, `editors.py`, `probe.py`, `runner.py`, `compose.py`, `cycle.py`, `snapshot.py`, `whole.py`, `gateway.py`, `unixshim.py`, `counterfactual.py`, `shellread.py`, `modelcf.py` (bounded evidence workflow; step- and model-level counterfactuals + the purity gate that decides what may be replayed) · rounds 110–123 add one deterministic checker per paper: `reuse.py`, `principals.py`, `intent_journal.py`, `handoff_audit.py`, `approval_audit.py`, `autonomy.py`, `skill_prune.py`, `team_safety.py`, `tool_graph.py`, `instruction_audit.py`, `fault_episode.py`, `api_contract.py`, `effect_recovery.py`, `effect_types.py`, `context_cost.py`, `expectations.py`, `governance.py`, `skill_compiler.py`, `skill_repair.py`, `skill_conflict.py`, `skill_cache.py`, `flow_guard.py`, `self_directed.py`, `harness_evolution.py`, `context_pipeline.py`, `step_zero.py`, `harness_record.py`, `conduct_audit.py`, `completion_gate.py`, `skill_retrieval.py`, `rule_retrieval.py`, `skill_quality.py`; round 124 adds `operational_policy.py` (realization, grounding, per-model affinity), `execution_policy.py` (reversal, frozen-panel replacement, amortization), `skill_adapter.py` (binding, preload re-check, evidence expiry) and `intake_gate.py` (deterministic trigger gate, mandate, shadow-first work); round 125 adds `memory_credit.py` (utility-over-relevance arbitration), `lesson_gate.py` (falsification-gated memory writes) and `security_lattice.py` (product taint lattice, capability attenuation, provenance ledger); round 126 adds `optimizer_memory.py` (root-cause records and continuity decisions), `detour.py` (attainment, residual work, trajectory classes) and `patch_probe.py` (control-gated verdicts, sibling-path divergence); round 127 adds `memory_poison.py` (payload lifecycle, propagation descendants), `trust_boundary.py` (identity/authorization/propagation across seven seams; fail-closed — identity, authorization and capability are required evidence, so an empty call is denied) and `gap_leak.py` (information gap, disclosure, submission-time verification); round 128 adds `provider_binding.py` (selection surface vs verified provider, misbinding outcomes and stability), `gateway_shape.py` (code mode, return-shape hints, paired utility, bounded fallback) and `scoring_mode.py` (pointwise/setwise/attention, reversal pairs, strict paired success); round 129 adds `reversibility.py` (R0-R4 classes, exact-restoration requirements, capture overrides, later-writer preservation, coverage/burden replay), `gain_control.py` (expected positive remaining gain, reference score, calibrated stopping under a quality allowance, tri-state verdicts) and `history_truth.py` (record-vs-world agreement, the falsified-record contrast, the record×world interaction, re-check diagnostics); round 130 adds `composed_harm.py` (cross-screen fact composition, the single-screen guarantee check, recognition-vs-action disconnect, channel and speaker effects, the commit-point gate), `measurement_spec.py` (nine measurement choices, the specification curve, the choice that decides a verdict, the minimum detectable effect, classifier families) and `trap_path.py` (bait on the path vs beside it, prevention vs detection ablation, authenticated fresh unreplayed alert gate, scoped and reversible revocation, bait-use false positives); round 131 adds `evidence_gate.py` (tool outputs as checkable cards, admission ruled from the input and the cards alone, the budget vs selection decomposition against a matched random gate, the first-order usefulness covariance), `stress_evolution.py` (utility-constrained parenthood with counterexamples kept, separate-coordinate Pareto fronts, posterior parent sampling, a stressor promoted only when the attack works AND the task survives, matched-budget search comparison with the linear-chain regression, cross-harness transfer) and `paired_trial.py` (paired counts, exact McNemar, the A/A noise floor and its minimum detectable effect, sign replication across strata, delivery/adherence/context cost, the validity funnel, post-hoc correction); round 132 adds `evidence_scope.py` (the `(source, check, phase, operation, witness)` item, fact vs finite verdict vs authorized scope, witness origin, the three forwarding obligations, reachability and UNKNOWN, the residual-vs-regression-vs-altered-context classification, replay of a repair's explanation), `round_controller.py` (a Champion that never regresses, factual-only lessons, the four-part decision object, the code guardrails, the context ladder, frontier-vs-local evidence) and `attestation_trust.py` (identity from the key hash, the six federated-certificate checks, build attestation of model/tools/prompt, per-call policy, the signed hash-chained log with its silent end, and the multi-model containment read); round 133 adds `criterion_verification.py` (per-criterion ternary verdicts, the two N/A cases kept apart, decomposition density, the false-pass rate and confident false passes, localization and the top-k cascade), `rubric_verification.py` (the three verifier principles, read-only environment alignment, UNMET F1 with over-acceptance vs over-rejection, the batch/cost ladder, a resolved ablation vs a strictness shift) and `doc_maintenance.py` (a resolved ticket as implicit supervision, the five-type gap taxonomy, the deduping tracker, self-review plus human authority, the before/after repair measurement); round 134 adds `priority_criteria.py` (a stated priority vs its assessment criteria, focus-not-criteria, opposite answers on the same focus, a criterion traced through search/citation/judgement, a reviewable interface), `value_disposition.py` (a fixed paired value statement, the effect against the no-values and placebo controls, the solver size/complexity split, self-modification and literature-derived values, values compounding) and `cross_env_tasks.py` (a joint task over shared entities, cross-environment data alignment, executable rules with negative cases, replay plus agent attempts, the structural curriculum, unseen-combination transfer); round 135 adds `resolution_budget.py` (sigma/tau variance decomposition, the repetition budget for a claimed margin, the resolution verdict, pairwise selection accuracy with false acceptance, posterior Quality@K against an equal-quality null, why single-run gains are noise), `replay_parity.py` (state digests and replay determinism, controlled variation that cannot move dynamics, numeric trajectory and pixel parity, the warm-up/median timing protocol, the four-gate speedup audit) and `dialogue_allocation.py` (a posterior over task allocations from action and utterance likelihoods, the entropy speech trigger, typed pick-up/set-down/delivery evidence, only-affected belief updates, deterministic dynamic arrival, timestep and speedup with standard errors); round 136 adds `selective_replay.py` (the selection multiplier at the observed p-value, the tail/body replay correction with the paper's unavailable convention, the corrected decision, Neyman replay allocation, why subsampling and not the bootstrap, the time/source/invariance audit, and why a self-applied family correction does not bind), `continuation_policy.py` (stop rate and burst detection at W=20/rho=0.2, per-bin gains and the diminishing verdict, impossibility judgments and their unproven relabeling, the six-field summary, the stop-aware compaction policy, judgment-vs-no-judgment runs, SCoRe with both component ablations) and `evidence_replay.py` (a knowable evidence state, the frozen provider record, post-hoc leakage and revealed outcomes, Brier and time-averaged Brier, per-question paired intervals, the provider spread against the model spread, memory steadiness and note cost); round 137 adds `deliberation_audit.py` (a typed artifact with its fixed metadata, type/tag/coverage F1, greedy one-to-one metadata matching with hard and soft scores, coverage-penalised summary quality, the grounding/keyword/few-shot ablations, and the design-choice and structure gaps), `complexity_frontier.py` (per-regime brackets and the least-resolved setting status, an open frontier and what a candidate closes, adversarial co-ascent outcomes, domain/review/certification before admission, certified vs provisional vs failed memory, and supported vs open obligations) and `work_transfer.py` (a benchmark gain against a work-change interval, inverse-variance pooling, the ceiling rule, the causal design, the reversal contrast and its placebo, four comparison widths, and the power a single upgrade has); round 138 adds `repair_audit.py` (repair churn, candidate reachability and the acceptance gap, the three loss mechanisms, intervention capability, label-free triage flags, the provenance and replay boundary, and a priced veto), `validation_ladder.py` (the A1-A10 autonomy ladder with consequence multipliers and floor rules, nominal vs effective autonomy, the eight controls, five behavioural domains with an oversight test, ten evidence categories and calibration stability) and `skill_grounding.py` (progressive-disclosure layers, the independent verifier and generator, equivalence checks, the six typed verdicts, session savings, and what the taxonomy and analyzer each buy); round 139 adds `context_folding.py` (three linked history levels under one handle, the recoverability contract, monotone demotion in a fold, the landing-priced trigger, normalized cost, and recovery through scan/ctx/dossier), `invocation_reliability.py` (local vs global rates and the propagation loss, the depth-one wiring check, pinned severity, unobservable recovery, conditional scoring, terminal-error share, the discrimination statistic) and `evolution_capabilities.py` (harness-updating spread, non-monotonic benefit with a ceiling, activation and adherence failures, agent-vs-evolver budget, extreme pairing, in-situ scoring); round 140 adds `handoff_governance.py` (a versioned anchor of gates and requirement primitives, three postures, halt attribution with the false-alarm penalty, the paired gain against its lower bound, and the five silence states), `session_protocol.py` (a finite-state protocol and its well-formedness conditions, per-state tool withholding, rejection before side effects, protocol-safe inheritance, linear budget splits, process compliance beside the outcome, and the pressure comparison) and `pipeline_traceability.py` (structured handoffs, stagewise repair and harm, the earliest unrepaired origin, planner primacy, the accuracy/cost frontier with latency carried, role casting and the accountable-vs-simple gain); round 141 adds `defense_envelope.py` (the A/B/C/D outcome split, component weight under label-memory conflict, backend arbitration, label content against length and format, memory dose, tool roles, why a second component is not an addition, and the four misreadings), `execution_fingerprint.py` (the initial outcome and ordered repair sequence, a Laplace-smoothed Markov profile, attribution with an explicit margin, why the sequence is required intra-family, the query budget, robustness, probe optimization and the conditions a fingerprint depends on) and `model_handoff.py` (a per-step local/verify/cloud gate with risk and budget shifts, six signal families, AUROC/Brier/ECE kept apart, budget-matched headroom, the success/cloud frontier, the minimized packet, recovery by failure type and routing saturation); round 143 adds `admission_schedule.py` (a provider profile, the admission slot, AIMD with a circuit breaker, deterministic backoff, the token budget's warn/checkpoint line, a priority queue with dependency DAG and cycle detection, the ablation that names retry as load-bearing, and the direct-vs-managed pressure comparison), `stateful_scheduling.py` (the HRRN score, event-driven MLFQ promotion/demotion, the starvation guard, HRRN batch packing, the KV preserve/discard/swap choice by estimated waste, per-stage prediction, the lifecycle JCT, the baseline comparison and load stability) and `capacity_pools.py` (five service classes and their protection ordering, the priority scalar, debt and burst EWMAs, KV/concurrency resource accounting, the ordered admission checks with the 429 path, reclaim ordering, protected latency and fair-share convergence); round 144 adds `transcript_privacy.py` (suffix-aware structural slots, format-preserving session-stable handles, guarded local rebinding that rejects traversal, spoofing and metacharacters, the session entity graph, literal/categorical/reconstructive leakage, workflow compatibility and the hot path), `privacy_memory.py` (the PL1–PL4 taxonomy with its default handling policies, a thresholded typed sanitize/restore pair, joint extraction F1, utility loss against no protection, leakage counts, and the strongest threshold within a tolerance) and `privacy_audit.py` (the five-attribute flow, PASS/ABSTRACT/BLOCK under PII, minimization or contextual integrity, exposure/extraction/disposition inventories, the spread collapse, stated-vs-enforced criteria and the auditor swap); round 145 adds `harness_update_gate.py` (the named-block harness and its digest, differential regressions vs shared failures, strict-majority confirmation, rollback localisation by gain retention, verification held apart from admission, the suite-normalised risk gate with its severe-case veto, utility with fixed penalties, transfer as an observation, and the eight misreadings), `experiment_ledger.py` (the five auditability desiderata, the pre-run scope/no-op/precondition guards, the control-plane keep-discard-fail rule, the one-terminal-record invariant, acceptance/invalid/provenance/artifact rates, the repeated-bad rate with its similarity threshold, the governed-vs-ungoverned counterfactual, the structural relabeller and the failure taxonomy) and `context_prefetch.py` (per-target sliding windows, online ordinal ranks over deltas with a bounded vocabulary, the narrow request/reply contract, arrival latency against inter-arrival time, local-vs-remote benefit on runtime and faults, drop-on-full degradation and the warm-up frontier); round 146 adds `redteam_coverage.py` (the three-level taxonomy, coverage per level, technique concentration, pairwise Jaccard distance, ASR at a stated budget, equal-sample and equal-cost comparison, post-hoc label validation and the six misreadings), `purple_loop.py` (a deterministic strategy dictionary, the weighted explainability score and its bands, the coverage reward that ignores repeated strategies, the rolling-dictionary collapse test, per-reward standardisation, the ASR/UA/BU requirements, train-time vs worst-case ASR, and the component ablation) and `render_defense.py` (the three operations, text-vs-image deltas, aggregation that hides an operation, the utility ratio by question type, rendering settings, candidate budgets, the reading/following dissociation and trusted authorization); round 147 adds `state_evidence.py` (the typed semantic state, sparse-delta reconciliation against the archive, acknowledgement as visibility-only, ranked revision-aware recovery with orphan/safety/recent fallbacks and caps, evidence locality, the bounded-replay vs unbounded-pending distinction, exact McNemar on paired outcomes and the token/time benefit), `evidence_review.py` (the four nested outcomes and three steps, the aided arms, shortlist recall and the oracle gap, the figure-only vs text-supported split, asserted conflicts against accepted diagnosis, the rubric/replay/human instrument checks, the near-miss taxonomy and the repeat band) and `uncertainty_context.py` (the paired uncertainty delta, the alignment control, the evidence-budget trend, harmful flips, the upstream-correctness probe, downstream entropy after a corrected decision and prompt sensitivity); round 148 adds `skill_cfi.py` (the compiled control skeleton, the enforce/guidance/unsupported disposition, the C/S/R/F admission checks, correlated results with captures, the violation taxonomy, the typed refusal with next legal steps, and the bare/basic/next-step recovery comparison), `memory_commune.py` (scoped personal/project/session items, approved-only writes, abstraction and localization before a boundary, the confirmed working memory with expected uses, citation resolution, item-level audit with its evidence source, desired-vs-actual alignment, the perceived-vs-actual gap and monitoring/control activity) and `sparse_eval.py` (the benchmark-balanced prior, the closed-form Beta posterior with its prior weight and variance, the exact prior-sensitivity bound, expected information value, Brier, the weighted budget ALC and calibration error); round 149 adds `budget_audit.py` (the finite-horizon `V0/Qb/Vb` values, the per-step `delta` and final-answer `eta`, the exact decomposition identity over the whole tree, the branch-to-selector anchor transition, the staged read losses, the routing gain, the `2 eps` bounds and the seven misreadings), `simulator_audit.py` (paired sensitivity with an interval, the 2.5th-percentile population rule, per-suite perturbation coverage, AUROC and retention for a filter, the three levels with their geometric headline, the per-level leader table and the evidence each level needs) and `program_judge.py` (the answer-to-grade formula, the floored mean of three programs, the rubric variant, the two error directions, tau-b ranking agreement, the label-gain curve, the break-even pool depth and the sandbox import policy); round 150 adds `requirement_loop.py` (issue normalisation, the triage disposition and artifact, the two-source consolidation with `covers`, admission's evidence package and its exclusions, the design and code review gates with a head-bound merge, the issue-flow counts, delivery beside pass, the generalisation share and the seven misreadings), `secure_replan.py` (the seven repair operators over pending subtasks, the four validity conditions plus the explicit-grant rule, the thirteen-condition failure vocabulary, the repair budget and rejection limit, the two close-out channels, the exposed path and the output check's effect) and `local_cost.py` (cost per solved task, the three-term energy decomposition, capacity and the KV cache, the bandwidth bound, the required rate, cached vs computed tokens, the budget notice, local vs cloud and the seven misreadings); round 151 adds `intent_contract.py` (the bounded goal that carries no command, NFKC-validated verbatim quotation, scope narrowing from a baseline, declaration coverage in the goal vs the command, exact McNemar, the outcome triple, bundled-request completion, the four reference categories, the three properties fixed by dispatch code and six misreadings), `evidence_warrant.py` (the WRC record, tri-valued admissibility with `?` never positive, the directed transport judgment, defeasible authorization with hard prohibitions first, provenance dependence and its variance-equivalent size, two-hop composition, the selective-revalidation cost condition and six misreadings) and `platform_eval.py` (dimension means and totals, Cronbach's alpha and the halo verdict, a least-spread three-tier split, non-compensatory gates with a weighted score, Wilson reliability with `pass^k`, cost-of-pass, the business-value identity and seven misreadings); round 152 adds `continuation_audit.py` (turn-end cuts, paired realism against the source session, eval-awareness capped by the real baseline, the deviation/consequence axes with their convention, the narrow judge's severity logic, mandate classification and coverage, the policy ablation and seven misreadings), `tool_extension.py` (verified trajectories from native annotations, per-tool retention with a 0.3-point cap, the new-tool gain, selection drift as total variation, the initiate/select split, extension cost and the admission gate) and `fast_path.py` (D/G/E nodes, the E share, threshold calibration to an agreement target, the confidence gate, the `(1-sE)+sE*kappa` identity, label smoothing, risk–coverage area and the ungated collapse); round 153 adds `context_tariff.py` (the age-weighted charge, the token/request/session bounds, the coverage condition with its break-even hit rate, the decay-family comparison, the tail-for-median test and six misreadings), `hypergraph_ke.py` (native ingest with model-gold refused, entity identity and alias classes, the two-hop join share, ADD/DEL/REFRESH with the provenance invariant and the append-only counterexample, intent routing, the named-file guarantee against top-k and the equal-persona OKE) and `belief_probe.py` (acting without citing, per-category rates, the log-linear scaling fit, the three depth axes, the three-way judge, metric independence and reality separation); round 154 adds `awareness.py` (the deterministic reducer, the frozen route cost with failure and open-circuit terms, observable regret, the bounded and freshness-labelled snapshot, host revalidation and dispatch, the A/B/C ablation with Wilson intervals and the five authority violations), `diagnostics.py` (the 45-type taxonomy in eight families, finding admissibility from requirement plus violation, the count/share scope bands, the defect/risk/waste severity arithmetic, Signal grouping that refuses label-only merges, run updates that cannot establish a fix, deterministic one-to-one occurrence matching and its coverage) and `orchestration_credit.py` (the exact interaction expansion order by order, the visit-count remainder and β, the interaction-aware Z2, empirical-Bernstein certificates with the larger bound, certified selection, the detection size, paired certified leaps, the complementarity trap and the three controlled-task gains); round 155 adds `intent_audit.py` (the intent DAG and its frontier, the hardened scope language, the schema-derived tool classes, the four audit checks with the local-read bypass, ASR at the first and harmful call with benign costs, the rejected γ/identity coupling and six misreadings), `write_integrity.py` (schema-derived tool classes and argument roles, the exact grounding set G(q), the committed-write prefix, the Mediator's ordered checks with execute/deny/ask, the two trace guarantees and the component ablation) and `context_regime.py` (total vs peak context, the context-factor price model at r=0.20, the six-section execution brief, FHA/EoCC/SAC comparison, bounded selective reads with growth, single-action compaction and the collapse check, the coin-toss counterexample and six misreadings); round 156 adds `skill_gate.py` (the Cold/Warm/Hot hierarchy, the three-critic conjunction, the injection gain, the individual/combinatorial taxonomy, the capability–contamination curve, marginal-gain selection, the recovery gap and lineage rollback), `skill_flow.py` (the closed-credit ledger, the zero-sum projection gate, wave/mean-field/dissipative regimes, the acoustic speeds and credit shock, the statistical instruments and the stall diagnosis) and `skill_evolution.py` (the Skill/Reference schemas, source-grounded evidence, the three-cause diagnosis, history-free candidate validation, regression-certified consolidation and the execution bounds); round 157 adds `takeover_eval.py` (the delivery triple, the requirement atom and its five components, the omission check, the RQ1–RQ3 diagnostics, the post-state score and the clarification metrics), `anytime_cert.py` (the time-uniform PAC-Bayes radius, the finite-grid log-M price, the structured prior, the label-aware margin law, water-filling allocation and selection optimism) and `longhorizon_eval.py` (all-or-nothing pass@1, the regrade protocol, the reliability gap, held-out splits and both grading errors); round 158 adds `memory_channel.py` (four write channels by trigger and authority, the nine structural vulnerabilities, the six attack classes, ASR/RSR with the strong/weak split, detector coverage by signal strength and the capability/security premium), `memory_authority.py` (write-time origin binding, non-malleable propagation, corroboration-gated elevation over independent domains, action-bound single-use authorization, the act gate, the malleability check, the theory↔benchmark separation and a bounded state model) and `exfil_defense.py` (the three-step exfiltration chain, four memory-layer defences with undefined backend pairs, per-flow utility with both means, the security/utility frontier and the dormancy sweep); round 159 adds `multiagent_formation.py` (the four formations, outcome shares against a coordinator, the participation curve, Jain fairness, consented vs unconsented interference, mitigation arms that must reach the coordinator, and the failure-behaviour split), `teammate_eval.py` (eight teamwork dimensions, the alone-gate, the teammate drop, the 1/0.5/0 conflict rule, the missed/gave-in/stopped-short split with the recognised share, inherited cheats and the audit) and `principal_policy.py` (principals with authority and private context, precedence with an ambiguity refusal, per-resource access control, selection F1, privacy/utility with over-refusal, required/optional meeting utility and the conflict effect), driven by the `forge.py` groups (`memory`, `episodes`, `contract`, `recovery`, `effects`, `context cost`, `commit`, `expectations`, `governance`, `skills stale|value|repair|prune|compile|optimize|conflict`, `capsule`, `flow`, `selfdirected`, `harnessevo`, `contextpipeline`, `stepzero`, `harnessrecord`, `conduct`, `completion`, `skillret`, `ruleret`, `skillquality`, `opspolicy`, `execpolicy`, `skilladapter`, `intake`, `memcredit`, `lessongate`, `seclattice`, `optmemory`, `detour`, `patchprobe`, `poison`, `boundary`, `gapleak`, `binding`, `gateway`, `scoring`, `reversibility`, `gain`, `history`, `composed`, `measure`, `trap`, `evidence`, `stress`, `trial`, `scope`, `round`, `attest`, `criteria`, `rubric`, `docmaint`, `priority`, `values`, `crossenv`, `resolution`, `replay`, `dialogue`, `selective`, `continuation`, `bench`, `deliberation`, `frontier`, `transfer`, `repair`, `validation`, `grounding`, `folding`, `invocation`, `capabilities`, `govern`, `typed`, `pipeline`, `envelope`, `tracefp`, `modelhandoff`, `admission`, `statesched`, `capacity`, `slots`, `privmem`, `privaudit`, `updategate`, `expledger`, `prefetch`, `coverage`, `purpleloop`, `renderdef`, `stateev`, `evidenceview`, `uncert`, `skillcfi`, `memcomm`, `sparseval`, `budgetaudit`, `simaudit`, `progjudge`, `reql`, `replan`, `localcost`, `intentc`, `warrant`, `platformeval`, `contaudit`, `toolext`, `fastpath`, `tariff`, `hyperke`, `beliefprobe`, `awareness`, `diagtaxonomy`, `orchcredit`, `intentgraph`, `writeguard`, `ctxregime`, `skillgate`, `skillflow`, `skilleve`, `takeover`, `anytime`, `longhorizon`, `memchannel`, `memauthority`, `exfild`, `formation`, `teammate`, `museprincipals`, `approvals`, `autonomy`, `teamsafety`, `toolgraph`, `instructions`, `nums`, `silentedit`, `ruleport`, `regret`, `compensation`, `mustsay`) |

## Harness evidence workflow

This is Longrun's own `src/longrun/harness/` package. It is not the external
Harness² upstream (arXiv:2610.14224): that is only a comparison arm in
`benchmarks/jobbench_compare.py`, and none of its code runs here.

Layout (2026-11-20), by runtime role:

* `harness/checks/` — the 157 report-only checkers: the per-paper groups plus the
  first-party readers of Longrun's own stores (`autodebug_register`, the register's
  open queue, its repeats and its unguarded fixes — `forge.py autodebug`). Pure data
  in, verdict out; only `core/forge.py` imports them.
* `harness/execution/` — the 9 gated executors (`probe`, `runner`, `editors`,
  `compose`, `contrast`, `whole`, `snapshot`, `gateway`, `unixshim`). Only
  `cycle` (with `dry_run=False`) reaches them, and only after
  `whole.readiness()` passes; tests inject a fake runner.
* `harness/` root — the 37 modules the running app imports (live turn seams,
  read-only HTTP surfaces and their support, including `hazard_notice`,
  `work_report`, `effect_state`, `compaction_brief`, `model_cascade`,
  `completion_signal`, `prefix_score` (the E-1 prefix score, `e3ba9d63482f`),
  `env_card`, `edit_loop`, `time_budget`,
  `harness_coverage` (round 171 — the ETCSLV self-rating),
  `run_metrics` (the per-run cost/latency census, `8ac70acea94c`),
  `docs_guard` (the tracked docs' links/anchors, read by the `harness` tool's
  `docsguard` action and by `forge.py docsguard`) and
  `graph_topology` — the ONE topology census read by `orbit/api` and
  `forge.py graph` (round 169), whose audit lives in `checks/` — below).
* `harness/domain_adapter.py` — the GEPA genotype of arXiv:2611.25380: a
  domain-scoped adapter over named fields (`system_prompt`, `tool_schema`,
  `skill`, `exemplar`, `planning`), composition with recorded right-biased
  overrides, the Eq. 4 retention check (a specialisation may not drop another
  domain), and the mapping from an existing proposal or cycle candidate onto the
  field it edits. Read-only; `cycle.run` reports the composed genotype of the
  candidates it supported, and `decide(approve)` stamps the field plus one
  `adapter` ledger row that `history()` reads back. `skills_miner.skill_retention()` feeds the
  retention predicate with recorded evidence (the target habit vs the rest of the runs), so an
  improvement that costs the off-target work is named, not averaged away. Imported by `cycle` and by
  `improve._save` (the decision stamp), so it counts as one of the root modules above.
* `harness/capability_protocol.py` — the evolve/held-out protocol (RRSI §4.1, HSI §4.1): a seeded
  split with a held-out digest, the A/A noise band, a per-run record (arm/model/suite/scores/n/
  tokens/date) and a like-for-like verdict. Library only — it runs no agent and calls no model; the
  first live run needs a configured provider.
* `harness/regularizer.py` — RRSI's search constraints (arXiv:2609.24972 §3.2–§3.3) as pure
  predicates: an annealed edit budget, an edit counter, a pre-scoring leakage screen, a
  noise-adjusted and cost-aware acceptance rule, a stall/exploration signal and structural pruning.
  `cycle.run` applies the budget and the leakage screen before any probe when `regularize` is on.

### The autodebug register, and its janitor (2026-12-16/17)

Structural problems the harness's OWN agents hit while working — a tool that lied about its
arguments, a retry loop, a contradictory harness message, a wrong method picked twice — go to
ONE register OUTSIDE every repo: `<data home>/autodebug/`, one file per problem, never
committed. The format and the protocol live in the mandatory skill
`skills/core/autodebug/SKILL.md`, injected VERBATIM into every system prompt by
`memory/skills.mandatory_bodies()`. A fix closes an entry with `status: fixed` + the evidence
and a rename to `--FIXED-<YYYYMMDD>` (a non-problem: `--OBSOLETE-<YYYYMMDD>`), and the rename
REQUIRES a guard — `pin:` (a regression pin that goes red without the fix) or `pin_exempt:`
with a concrete reason.

The closer is a DEDICATED recurring session: agent `Janitor (autofix)` (A8) driven by routine
`autodebug-janitor` (daily 04:00), whose brief is the skill's Triage section — read the
register, fix at most 3 entries or ~30 minutes ONE at a time through `evolve`, close each
with the protocol, report once, stay silent when nothing is open.

Since 2026-12-17 the janitor is a PINNED resident session, like the Architect: undeletable,
and reaching the exclusive (`namespace.tool`) tools through the SAME `SYSTEM_SESSIONS` set
(no second gate). The three residents live in ONE table, `architect.RESIDENTS`
(id, title, stateless, undeletable): `SYSTEM_SESSIONS` (who is systemic) and
`UNDELETABLE_SESSIONS` (who the delete guard refuses) both derive from it, and
`ensure_resident_sessions()` repairs them all at boot. The janitor is NOT stateless — its
transcript IS the round log — and its `A8` is pinned in `agents.PINNED_AGENT_IDS` so the
routine's `agent: A8` binding survives a registry reset.

The register was WRITE-ONLY until 2026-12-17: nothing under `src/` read it, and registration
dedup scanned OPEN files only, so a defect that came back after its `--FIXED` rename looked
exactly like a brand-new one — the same class could be "fixed" every night unnoticed.
`harness/checks/autodebug_register.py` (read-only, `forge.py autodebug`) is that read: the
OPEN queue already ordered by severity × occurrences, the REPEATS (a declared `repeat_of:`, or
a class-key overlap named `suspected` — a pointer, never a claim), the `--FIXED` entries that
carry no guard, the per-day rounds (opened / closed / repeats) and a trend verdict that stays
`not-enough-data` below three days of activity, so "better each round" is a number instead of
an assertion.

### The spec 0–18 programme (2026-12-19)

One programme, four structural additions, each with ONE home:

- **Pre-ship gate.** `harness/checks/preship_gate.py` + `scripts/preship_gate.py`
  + `config/preship.yaml`: a deterministic gate over the diff (scope,
  guardrails, targeted tests, secret scan, post-restart health, an independent
  review bound to the exact SHA). A required step red, missing or skipped
  blocks the ship (exit 2); evidence lands at
  `<repo>/.longrun/preship-evidence.json` (or `--evidence-out`).
- **`evolve.review` parity.** `core/evolution.py` (`review_selection(...)`)
  delegates to the SAME `core/repogit.py` review path the WebUI Review Diff
  uses: a commit selection (list or range) plus free operator `instructions`
  appended to the reviewer prompt. Tool and panel are one implementation,
  not two.
- **Two core skills.** `debug` (isolate the exact low-level cause, generalise
  to the failure class, fix the class at the shared level, pin the class) and
  `report-to-user` (always-on: verdict first; done / not-done-with-reason /
  blocked-with-unblock; a mandatory "what is broken + upgrade" section).
- **Structured failures.** Tool dispatch returns failures as typed records
  (type, phase, error) on every path, and a tool failure never kills the run;
  the verifier's failure report names expected vs observed, `file:line` and
  the next concrete step (`plan/verify.py`). The code-index default is the
  cheapest OpenRouter embedding in the catalogue, and `config/` carries a
  per-tool observation budget for context trimming.

The same window wired GitHub Releases: pushing a `v*` tag publishes the
release (semver-only, idempotent — `.github/workflows/release.yml`; see
CONTRIBUTING.md).

### Wired vs report-only

The package is a measurement and verification library, not a set of runtime
guards. Two statuses coexist and must not be confused.

**Wired into the running app** (they read live state or participate in a real
path): `snapshot.py`, `whole.py`, `gateway.py` and `unixshim.py` for the frozen
experiment runtime below; `counterfactual.py` and `modelcf.py` behind
`api_v02.counterfactual_run` / `model_counterfactual_run` (`POST
/api/sessions/<id>/counterfactual`, `/counterfactual/model`, and the `sessions`
tool's `counterfactual` / `model_counterfactual` actions); `backtrace.py` and
`verification_transport.py` behind `GET /api/sessions/<id>/backtrace` and
`/transport`; `plan/stopping.py` behind `/stopping`; `tools/registry.py`
`TOOL_EFFECTS`, the single owner of each declared tool effect that the
catalogue publishes; `effect_types`, whose `escalation()` runs in
`api_v02.tool_action` and `api_v02.gated_call` before dispatch; and
`intent_audit`, whose objective-scoped DAG (`from_objective`) is built from the
run goal plus the live catalog in `api_v02.tool_action` (its read bypass is
limited to LOCAL reads: an external MCP tool — `client__tool` — is an external
read by construction, so a tainted `github__search_code` is audited, not
bypassed); and `effect_recovery`,
whose `adjudicate()` runs in those same two doors (`_recovery_escalation`). An
automatic approval is upgraded to `required` for a declared `delete`, for an
exact repeat of a non-idempotent call that already executed in the run (the
chat path feeds the session's recent `tool_cards` in as that trace), for a
retry of a non-idempotent call on the SAME object after an ambiguous
(timeout/kill) outcome — unless a declared read-back of that object reports the
object ABSENT (a read that was refused or failed for another reason says nothing
about the write, so the retry still asks) — and for a declared mutating tool the
objective did not authorize. The recovery record is built from that trace: the capability flags
come from `TOOL_EFFECTS` (`idempotent` and a derived `read_after_write`), the
obligation is the proposed action on one object, and `retry` is the proposed
next action. The exact-repeat identity is the caller's arguments: the gate's own
workspace injection is not part of it, and a trace row is normalised the same way
the proposed call is before either side is digested. `approval_audit` also participates: the approval store itself
produces its four observables — `create()` records the generated call,
`decide()` the human decision, `record_outcome()` the dispatch and the native
effect with the tool's own evidence as witness — and `forge approvals audit`
with no FILE audits that live store through `approvals.audit_records()`
(refusal safety and authorization completeness are then statements about the
running gate, not about a hand-written file). An ambiguous outcome (a
timeout/kill, exit 124/137/143) is recorded as `applied: None` and counted as
`approved_unknown`, not as lost approved work; only an observed non-effect is
`applied: False`. `from_objective` only withholds a tool
with a declared effect: untyped and read tools stay authorized, and a goal that
names no namespace or effect verb authorizes everything, so generic prose never
invents a restriction. These are approval gates, not denials, and
`approvals.mode=full` remains the operator's explicit "never ask" opt-out.

`memory_channel` and `memory_authority` participate on both sides of the memory
path. At write time, `memory.store()` records `origin` and `trigger` on every
record (an older caller gets `agent`/`policy`); the `memory.store` tool binds
origin to the CALLER — `agent` — instead of honouring the model's `origin`,
keeps the forged claim as `origin_claim`, classifies the write as the
explicit-instruction channel (C1), and stores the bound act class. The same
binding covers `memory.set_core`, the CORE block injected into every prompt and
a declared write in `TOOL_EFFECTS`; it used to be the one memory write with no
provenance. The tool gate marks a write `untrusted` when the proposing context
carried untrusted content, and its content is tracked per run (bounded per run
and in the number of runs; a run's bucket is dropped when `RUNS` evicts it). At
act time, `api_v02._memory_gate` runs in
`tool_action` and `gated_call`: an automatic approval is upgraded to `required`
when a declared mutating/external call carries content from that untrusted
memory, because `memory_authority.gate()` denies it unless corroborated or
covered by a fresh action-bound authorization. `from_memory()` is the adapter
that turns a stored record into the authority item both checks consume.

Both `intent_audit` and `write_integrity` read the same schema record:
`tools/registry.py` `tool_record()` is the ONE bridge from a live spec to the
flat `args`/`required` shape, and `harness/tool_policy.py` is the ONE
verb/role classifier they share (the old independent lists had already drifted).
`write_integrity.mediate()` therefore classifies real tools instead of denying
them as unclassified, but it still has no live caller: a call needs a
request-grounding set and a committed plan, neither of which the runtime
produces yet.

**Report-only** (measurement, not enforcement): the deterministic per-paper
checkers added from round 110 onward — `trust_boundary`,
`write_integrity`, `context_regime`,
`skill_gate` and the rest of the `harness/` list above — and
the `forge.py` groups that expose them. Each reads a JSON record from disk,
calls one function and prints a verdict; no agent-loop, approval,
tool-dispatch or HTTP path calls it. Memory provenance and the act-time memory
gate are the exception already described above; what stays report-only is the
schema-derived write policy (`write_integrity.mediate()` has no grounding set or
committed plan) and the trust-boundary gate (no seam emits identity,
authorization and capability evidence). A checker's verdict is evidence about
the record it was handed, never a statement that the live system is protected.

`effect_types.verify_trace` stays report-only (the live gate uses
`escalation`), and its findings follow the declared contract: a read clears a
prior write, an append is never a repeat, and a tool's own declared read does
not satisfy `delete-without-read` (that rule measures the agent's trace, not the
tool's precondition). `coverage` reports an invalid declaration as `invalid`
instead of folding it into `untyped` and counting it twice. `tool_graph.rank`
never recommends an edge whose only evidence is failure. `reversibility.classify`
takes the highest matching rule, so reordering the rule list cannot lower a
class, and `capture_override` accepts only R1 and reverts to the base class when
the capture contract is incomplete.

Promoting a checker to enforcement is deliberate work, not an implied
consequence of the module existing. The cut points are the tool gate
(`tools/registry.py` plus dispatch), the memory write path
(`memory/stores.py`), and the approval path (`tools/approvals.py`). Until such
a change lands, treat the report-only groups as a measurement surface.

`GET /api/harness/cycle` reports the effective enable flag, whole-run readiness,
canonical library counts and last cycle. `POST` defaults to a dry run: build a
**session aggregate** from existing `memory.stores` tool cards and current
workspace deliverables, then list relevant library entries. It calls no model.

Editors generate ephemeral skill/guardrail candidates, reusing complete bounded
library files with hash provenance. A cycle now freezes ONE matched input package
(`harness/execution/snapshot.py`: code, config, skills, rules, workspace, per-file SHA256),
executes a **reference run**, then each candidate as a hardlinked variant that
differs only by the declared component. `repeats` (1–3) executes paired
reference/candidate runs; reflection raises confidence only when every repeat
agrees and still returns `NO_ENTRY` for durable library writes.

Production execution is confined by `harness/execution/whole.py` through the existing
`sandbox` launcher: pinned image digest (`deploy/harness-runtime.Dockerfile`),
`--network none`, read-only `/input`, bounded tmpfs writes, dropped
capabilities, non-root, resource limits, and verified container removal. Model
access is the ONLY channel: a Unix socket serves `harness/execution/gateway.py`, which
forwards to one fixed loopback upstream and one allowlisted model under request,
body, token and time budgets. The container's loopback TCP is bridged by
`harness/execution/unixshim.py`; the gateway remains the policy owner.

Readiness is reported by real checks (`readiness()` in `whole.py`): POSIX,
non-root, pinned image present with matching identity, configured model,
loopback upstream, reachable daemon. `LONGRUN_HARNESS_ENABLED=1` is not enough.
A verified experiment (two distinct clean runs, each bound to its own package
digest: the frozen reference package and the hardlinked variant that differs from
it by the declared delta, executed successor, `improved` verdict) may create ONE
`origin=harness` proposal; the existing `util.improve` approval path applies it
only when that evidence is present. Selection is not causality or transfer; the
report says so.

Limits stay explicit: Docker shares the host kernel (a hostile-code threat model
needs a VM boundary), launcher-crash recovery and daemon-in-flight creation are
not proven by a cleanup query, the profile is a deliberately reduced
runtime (no MCP/host credentials), and no local scientific superiority is
measured. Rules, skill discovery, approval, atomic-write and path owners remain
authoritative.

### Replaying one step (the agent's own diagnosis)

`harness/counterfactual.py` changes ONE fact of a recorded call and reports whether the
observation moved; `harness/shellread.py` decides what may be replayed (a pure read, both
sides of the intervention). `api_v02.counterfactual_run` is the ONE implementation behind
every surface — `POST /api/sessions/<id>/counterfactual`, `forge.py sessions
counterfactual`, and the agent's `sessions` action `counterfactual` (`card` dereferences
the `#handle` the compacted manifest prints). The replay goes through `gated_call`, so
policy, approvals and workspace are the normal ones; a write is refused before anything
executes. The answer goes one step further than the observation: `counterfactual.synthesize`
turns the moved fact into the REPAIR it implies — a `fail->ok` flip is a repair naming the
changed key from → to, and `fail->fail` / `ok->ok` / `ok->fail` say why the flip is not
one (the fact fails anyway, there was no failure to repair, or the fact INTRODUCED the
failure). The `repair` rides the route answer and the CLI line.

`harness/counterfactual.score` is the CHAIN over those steps (CausalFlow's causal
responsibility score): given the per-step records the chain runner produced, it scores
each step by the indicator that replacing it alone flips the outcome to success
(`CRS(si) = I[V(τ′)=1]`) and names every step with responsibility 1 — exactly one is
the culprit, several is a tie at the top (`multiple-sufficient`, no unique cause), none
says the trace cannot be attributed to a single fact. `api_v02.counterfactual_chain_run`
replays each step through the SAME `counterfactual_run` body and aggregates with it, so
policy and purity are identical; `POST /api/sessions/<id>/counterfactual/chain`,
`forge.py sessions counterfactual-chain` and the agent action `counterfactual_chain`
are its surfaces. The chain is bounded at `counterfactual.CHAIN_MAX` (12) because each
step is one replay.

**Typed provenance (HD-4).** The event log records `caused_by` — the one TYPED edge
between events: a child names the parent event it derives from (a `tool.result` names the
`tool.call` that produced it), validated to a positive event id at the single `publish`
choke point so a garbage value never becomes an un-walkable edge. `events.lineage(event_id,
depth=8)` walks that edge UPWARD (point lookups, never a scan) and answers "which recorded
events does this step derive from" — newest-first `chain` plus why the walk stopped
(`truncated_by`: `None` / `depth` / `cycle` / `missing` / `no-event`). `GET
/api/events/<id>/lineage` and `forge.py events --lineage ID` are its surfaces; the walk is
read-only and needs no second store. Every producer of a real tool pair sets the edge — the
run loop (`tool_action`), the external doors (`gated_call`: `POST /api/tools/call`, the plan
runner, ACP, the Telegram channel) and the chat loop's tool pair in `agent.py`; the synthetic
harness-action pairs (`todo.*`/`subagent`/`dispatch`) are single blocks and are not linked.

`harness/modelcf.py` is the other half: replace ONE user message of the stored transcript
(an observation or a nudge), re-issue one model call and compare the next action
(`same-action` / `different-action`). Nothing executes, so this works on a failing turn
whose step was a write. `api_v02.model_counterfactual_run` is its one implementation; its
`fidelity` is `transcript+live-system` — the volatile per-turn blocks are not restored and
every answer says so.

### Learning -> Matrix bridge (one reviewed path)

The evidence loop can now also update the mutable Matrix zone, without giving
the model a second code lane. The zone itself (`src/Matrix/`) is a standalone
local Git repository — `src/Matrix/.git`, capped at 20 commits — and the Longrun
checkout ignores it, so the IDE lists Matrix as its own repository and the two
histories never mix; the reviewed tools that ship are versioned in Nucleous under
`src/longrun/tools/promoted/` and loaded by `core.matrix.discover_promoted_tools`.
`matrix.promote_to_nucleous` records the promoted file in THIS checkout (the
Matrix source is gitignored, so the destination is what can be committed), loads
the copy once from its new path and moves it back to Matrix if it cannot import
there, and reports any promoted file that fails to load in `matrix.status`
(`promoted_errors`) instead of dropping it from the roster silently.

- Editors may emit `matrix_tool`, `matrix_hook`, `matrix_module`, `matrix_skill`
  and `matrix_rule` candidates. They stay ephemeral.
- The candidate's runtime path comes from the Matrix owner
  (`core.matrix._resolve_target_path`), which refuses absolute/traversal names;
  the frozen package carries `src/Matrix` plus the Matrix runtime `rules/` and
  `skills/`, and the container is bound to them
  (`LONGRUN_MATRIX_SRC=/input/src/Matrix`, `LONGRUN_MATRIX_DOT=/input/matrix`).
  The host lane refuses Matrix kinds: it would test a copy nobody loads.
- A verified experiment admits at most ONE bundle, all-rules or all-Matrix.
  A mixed bundle is refused because one package delta cannot attribute both.
- Approval (`util.improve.decide`) re-checks the matched runs, requires an
  `improved` contrast for Matrix, verifies every artifact SHA256 and delegates
  the write to `core.matrix.apply_learning`: whole-bundle validation (kinds,
  containment, hashes, `compile`), a checkpoint for code, atomic writes, then a
  hot-load whose new errors roll the entire bundle back. Nothing enters Nucleous;
  graduation still needs `matrix.verify_target` + the dedicated
  `allow_matrix_promote` checkbox.
- `matrix{action:'load_module'}` imports ONE arbitrary Matrix module on demand.
  It is never executed at boot, and import failures (including `SystemExit`) are
  isolated like any other dynamic artifact.
- The MINING lane reaches the same gate (EV-17). `skills_miner.forge_bundle` is the
  one owner of the generated module (validation + bytes + sha); `improve{forge}`
  and a human-approved `improve{evolve}` write those bytes and prove them with
  `matrix.run_test` + `matrix.verify_target`, while the background end-of-turn
  pass has no approval of its own and therefore opens a PENDING `matrix` proposal
  with the same bundle — `util.improve.decide` applies it through
  `core.matrix.apply_learning`. The `matrix` approval policy (`approvals.kinds`)
  decides: `auto` lets the background pass write, `required` (default) proposes,
  `denied` emits nothing.
- A forged module is proven by BEHAVIOUR, not by its refusals (EV-19).
  `skills_miner._forge_test` generates the proof that `matrix.run_test` executes:
  step order, the caller's arguments reaching each step, a failing step stopping
  the run, the ok-count, plus the three refusals — the dispatcher is stubbed
  through `sys.modules`, so the proof needs neither the harness nor a config.
  `core.matrix._drop_bytecode` / `_drop_bytecode_file` run before a hot load and
  before each spec load, and `run_test` executes with `PYTHONDONTWRITEBYTECODE=1`
  and a private `PYTHONPYCACHEPREFIX`: CPython keys a `.pyc` on
  (source mtime in SECONDS, size), so a same-second same-size rewrite would
  otherwise attest bytes it never ran.
- `skills_miner.forged_usage()` is the OUTCOME-attribution owner (EV-20): it walks
  the forged modules (only those whose head carries the forge marker), the run
  history and each module's mtime, and answers `used ×N` / `never used · N run(s)
  since it landed` / `new` — the same object `/api/improvement` serves and the
  WebUI renders.
- `skills_miner.abstract` is the ABSTRACTION owner (EV-22), and the only step that
  reads a repeat as a procedure: ONE single-shot completion (`improve.single_shot`,
  role `reviewer`, injectable call seam) answers
  `{compact, name, goal, why, confidence}`. The record is stored on the draft
  (`abstract`, plus `purpose` = goal), `forge_from_draft` reads it, and the module
  is therefore `learned_<meaning>_<hash8>` with the goal as its description;
  `compact: false` means the repeat is a habit and nothing is written.
  `evolve_once` runs it before the forge bound (`abstract_per_run`) and fails
  OPEN when the model is unavailable — naming degrades, the code gate never does.

Skill identity is canonical: the repository library and the Matrix runtime are
one namespace, the repository copy wins deterministically, and a shadowed folder
stays visible (`skills.shadowed_skills()`). `skills.install_skill_dir` is the
single writer for `skills/created`, used by both automatic promotion and Matrix
graduation, so neither path can clobber an existing skill.

Machine-mined skill DRAFTS are a third, earlier state: `<DATA>/proposals/skills/<name>`
holds a `proposal.json` but is neither a pending proposal nor an installed skill.
`improve.list_drafts()` (one owner of the folder, `improve.DRAFT_DIR`) is the
read-only view of that state, surfaced by `GET /api/improvement` as `drafts` /
`drafts_total` / `drafts_unreadable` and rendered in the Improve panel as material:
"verify, then promote — nothing here is installed".

A draft moves on by one path: `improve.sweep_drafts()` prunes the junk (single-tool
loops, below `min_len`), `skills_miner.ensure_check()` synthesizes `skill.json` /
`runner.py` / `check.py` when the draft has none, `verify` runs that check in the
sandbox and `promote` archives only a green draft under `skills/created`. Both the
`improve` tool (`verify`/`promote`) and the approval path (`decide`, for a skill
proposal bound to a draft with `target_path`) call those three functions — the
same owner each time, so a mined draft can never be unverifiable-by-construction.
Whether a draft already IS a live Matrix tool is not a stored flag: the row asks
`skills_miner.forge_target()` and checks the module, so `matrix.remove` stops the
claim at once and the panel hides the forge action for a live one.

### Evolve via isolated git worktrees (2026-12-03; generic target 2026-12-05)

Real recursive self-improvement, safe by construction. ONE tool, `evolve`, with two
TARGETS: by DEFAULT it evolves the ACTIVE WORKSPACE repo (any codebase the agent is
working in, ungated, on that repo's own current branch); `evolve{self:true}` evolves the
harness ITSELF, gated by the operator's `approvals.allow_nucleous_write` switch
(repurposed as the SELF-EVOLUTION switch — it no longer lifts the Nucleous write gate):
OFF ⇒ every SELF write verb refuses; ON ⇒ the agent builds an evolutionary tree. An
experiment is a real git worktree on branch `evo/<name>` created OFF the base
commit, which is tagged `evo/base-<name>` before the tree is used; the agent
edits the harness only INSIDE that tree, runs the battery there, `commit`s it
(the ONLY way a self-evolution commit is written: the subject is
`evo(<name>): <summary>` + a `Changes:` list + `Why:` + an Experiment/Base
trailer), `review`s it (a GitLens-level read: history, per-file diff, risk
signals — run BEFORE the merge), then `merge` lands it on the integration branch
(`Experimental-Refactor`, `--no-ff`, optional push) or `abandon` removes it.
`merge` lands any branch — an `evo/<name>` experiment or a FOREIGN branch
(`fix/*`, `auto/*`, any existing ref, passed by full name) — under the same
gates (dry-run, loss-risk, undefined-names, restore tag, test oracle; the
undefined-names gate runs ruff F821 on the files the branch touches and DECLARES
a skip when ruff is not installed). The `evo(<name>):` tip
format is the evolve-commit contract, NOT a merge requirement (operator order
2026-12-15): a foreign tip is identified by the merge, never re-copied.
Every session, team
member and subagent may call `evolve`; a UNIQUE `name` gives each caller its
OWN worktree, so experiments are parallel by construction. `master` is operator-only — a merge onto it is
refused. Every `merge` tears a restore tag `evo/restore-*` FIRST (a `git stash
create` commit when the tree is dirty, else HEAD), so the previous configuration
is always one `git reset` away — the deterministic "a restorable commit exists
before the harness changes" guarantee, enforced in code, never left to the agent.
`rollback{name}` is the counterpart of `merge`: it finds the newest `merge(evo):
integrate <name>` on the integration branch and `git revert -m 1` it, so the
previous configuration returns WITHOUT rewriting history (clean tree required;
`master` refused). Verified end-to-end on the live checkout: a worktree was
created, edited, tested, merged (`482a5ec0`, restore tag `evo/restore-*`), and
`abandon`ed — the merged change (`ad56a67865aa`) then ran from the integration branch.

**Parallel branches without a mess.** A UNIQUE `name` isolates each experiment, but
nothing told a caller which OPEN branches COLLIDE before merging. `evolve{action:
'overlaps'}` (model-free, unlike `review` since 2026-12-16 — review runs the AI
reviewer pass unless `ai:false`) reports the file set each open experiment
would MERGE — its own change since it left HEAD (`merge-base(branch,HEAD)..branch`, so
a `rebase` never counts a peer's already-merged work) — the intersecting PAIRS with
the shared files, and `behind_head`. `plan` turns that into a deterministic integration
ORDER: disjoint experiments first, overlapping ones grouped in chains where only the
smallest-diff branch merges as-is. When an experiment is left behind by another merge,
`rebase{name}` re-attaches it to the moved HEAD and, because a rebase linearises (the
branch would vanish from the graph), it also TAGs `merged/<name>` at the new tip
(`_tag_merged`) so the provenance survives a later fast-forward; `continue` of a rebase
re-tags it. A conflict is HARMONISED, not
abandoned: `rebase{name, resolve:true}` leaves it OPEN in the worktree and names the
files for the agent to reconcile (both intents + the common ancestor), then
`evolve{action:'continue'}` refuses while a marker remains and finishes the operation,
and `evolve{action:'abort'}` gives up; a plain `rebase`/`merge` still aborts and NAMES
the files. A branch with nothing pending leaves the plan. The strategy itself (one
capability per branch, small blast radius, check overlaps/plan before merging, restart
discipline, never `master`) is the mandatory `gitevolve` skill (`skills/core/gitevolve/`,
frontmatter `always: true`), injected verbatim into every system prompt — the single
source the built-in `## Git workflow` pointer, the `architect.md` role and the `git`/
`evolve` tool descriptions defer to.

Because a self-evolution can poison the very process that would fix it, an IMMUTABLE
in-repo watchdog (`src/longrun/watchdog.py`, stdlib-only, systemd user timer,
write-locked for every tool door) owns the rollback: it tags the failed commit
`evo/watchdog-failed-<ts>`, writes the unit's own boot error to
`<state>/failed.json`, `git reset --hard`s to `last_good` and restarts. The restored
harness then (a) REPORTS that error on the next turn
(`core/evolution.boot_failure_block`, current user turn, never the system prompt) and
(b) REPAIRS ITSELF with no prompt from anyone: `core/self_repair.py` is armed by
`core/httpapi.main` at boot, opens the failed tag in a fresh worktree, fixes the root
cause, runs the battery, merges only when green, acks the record, then restarts to
prove the boot. Bounded (attempt cap + cooldown, escalation instead of a loop) and
visible (`Self-Repair <tag>` session, up to three turns in the same session — a turn
that ends with the record open is continued). The last steps are MECHANICAL and the
harness owns them: `_settle()` closes the record on verified facts — the experiment
restores the last-good tree (pure revert), its commits are already in HEAD, or it
passes `merge`'s own guards (then the harness merges it) — acks, and schedules a
restart that spawns no continuation turn; nothing settles while another turn runs. A
pure revert needs no new test, since `evolution.same_tree`/`is_ancestor` are the two
facts both paths read.

Owners: `core/evolution.py` (the git worktree controller + restore points +
structured commit + review + the parallel-branch reads `overlaps`/`plan`/`rebase` +
the target resolver `resolve_target` + the conflict actions `continue`/`abort` +
prompt text), the `evolve` tool
(`status`/`prepare`/`create`/`list`/`diff`/`commit`/`review`/`overlaps`/`plan`/
`rebase`/`continue`/`abort`/`merge`/`abandon`/`rollback`; `config/tools.yaml`
`tools.evolve` row; the STRATEGY is the mandatory `gitevolve` skill under `skills/core/`,
injected in full), the `evo:`
config block (worktrees root, branches, remote — a LISTED section: `registry`
`DEFAULT_CONFIG` + `_merge_into`, or the block is silently dropped), the
`self-evolve` prompt section
(`model/prompt.py`) that renders `MODE: ON/OFF` so the agent can READ the switch, the
GENERAL `## Git workflow` rule in the built-in `RULES_POLICY` (`agent/agent.py`) — the
merge + conflict-harmonisation procedure for EVERY repo, not only self-evolution — and
the guard (`tools/matrix_guard.py`): the checkout's Nucleous is ALWAYS
protected and is never written in place — the worktree (outside the checkout) is
the only self-evolution write zone, so "raw Nucleous writes happen only inside
isolated worktrees". Shape validated by `2609.37834` *Mixture of Self-Improving
Branches* and `2607.13683` *Self-Evolving Agent Harnesses via Gated Semantic
Quality-Diversity*.

### The self-evolution watchdog — the immutable in-repo safety net (2026-12-03)

A self-evolution is only safe if a broken result cannot kill the agent permanently. If the
agent rewrites the harness, merges it and the restart fails on a syntax/runtime error, the
process that would fix the tree is the very process that no longer boots — evolution stops
forever. The answer is a supervisor the evolution can NEVER rewrite.

- **It lives INSIDE the repository** — `src/longrun/watchdog.py`, shipped with every clone
  (the operator's 2026-12-03 correction: an out-of-repo copy would be missing from a fresh
  clone, and `.longrun/` outside the repo is agent-writable anyway). It is stdlib-only and
  standalone — it does NOT import the harness, so a broken `agent.py`/`__init__.py` cannot
  stop it. A systemd USER timer `longrun-watchdog.timer` (`OnBootSec=30` +
  `OnUnitInactiveSec=60`, `Type=oneshot`) runs `python3 src/longrun/watchdog.py` every 60 s;
  `deploy/install-watchdog.sh` installs the units for any clone (one command, discovers the
  repo, records `~/.config/longrun/evo-repo`; `--uninstall` reverses).
- **It is HARD-CODED write-locked** in the harness's own doors — `tools/matrix_guard.py`
  denies `src/longrun/watchdog.py` in `check_write_allowed` (fs.write/fs.edit),
  `check_python_write` (python.run) and `check_shell_command` (shell.exec: a redirect, a
  `python -c` line, or an `rm`/`mv` of an ancestor that holds it). The match is on the
  realpath TAIL, so the lock holds for the checkout AND for every evolution WORKTREE — where
  the checkout-relative Nucleous gate does not reach. It is NEVER lifted by the
  self-evolution switch: no checkbox, flag or mode unlocks it (`config/tools.yaml` carries
  the same deny for the shell spellings). Changing the watchdog is an operator-reviewed
  commit, never an agent action.
- **Each tick** (no model, no network beyond localhost): **HEALTHY** (`GET /` 200) →
  records `last_good = HEAD` **only when the RUNNING process started at/after the HEAD
  commit** (`ActiveEnterTimestamp` ≥ the commit time), so a merge that landed but has NOT
  been restarted yet is never mistaken for good. **UNHEALTHY** → if a distinct `last_good`
  exists, it TAGS the failed commit `evo/watchdog-failed-<ts>` (kept forever) and `git reset
  --hard <last_good>`, then restarts the unit — the healthy harness returns and can inspect
  the failure. Nothing is deleted; with no distinct good it does nothing (never a blind
  reset). State (`<data>/evo/last_good`, `watchdog.log`) is store-denied too.
- Pinned by `8c0ffca1484d` (rollback, keep-failure, freshness) and `d12f6353b547` (the hard lock — every
  door, both roots, not liftable by the switch).

### Self-evolve: who owns which state (one map, two entry points)

"Unify" here means one lifecycle, not one file: the modules have disjoint jobs, so
merging them would touch the agent loop, the registry, the Matrix guard and the
frozen snapshot at once for no behavioural gain. The states and their single
owners:

| state | entry point | owner | what it means |
|---|---|---|---|
| tool sequence recorded | agent turn | `skills_miner.record/history_rows` | raw material, not a skill; only a name the registry ACCEPTS is recorded (`_dispatchable`), because the loop's own pseudo-actions (`batch`, `subagent`, `dispatch`) can never be replayed. The row also carries HOW the turn ended (`outcome`) and WHAT it asked for (`purpose`); a row without an outcome is UNKNOWN and is never read as a success |
| mined draft (`proposals/skills/<name>`) | end-of-turn pass or `improve{mine}` | `improve.sweep_drafts` + `skills_miner.draft/synth` | material; `mine` annotates each candidate with the outcome split and the most common purpose of its runs, and refuses a pattern whose known runs ALL failed; `prune_junk` drops drafts whose steps are not dispatchable |
| harness candidate (`skill` kind) | harness cycle editor | `harness/editors.propose` → `probe.stage` | material tested by a matched run |
| verified | `improve{verify}` / `decide` | `skills_miner.ensure_check` + `verify` | the sandbox check went green |
| proposal (`scope=skill`, bound to a draft OR to tested bytes) | mined draft or matched experiment | `improve.propose` | ONE decision object |
| installed skill | approval, or `evolve` when `approvals.kinds.skills=auto` **and** the sealed held-out suite is installed | `skills_miner.promote` (draft) / `skills.install_skill_file` (harness bytes) | never clobbers an existing skill — it supersedes it (retire + swap); one ledger `promote` row per install |
| forged Matrix tool (`learned_<slug>.run`) | `improve{forge}` on a draft, `improve{evolve}` (human-approved), or the background pass when `approvals.kinds.matrix=auto` | `skills_miner.forge_target` (the naming) → `skills_miner.forge_bundle` (validation + the exact bytes) → `skills_miner.forge_matrix` → `matrix.scaffold` → `matrix.run_test` → `matrix.verify_target` | executable, but only after its own generated test and the sha-bound contract gate pass; removed when they do not. `evolve` asks `forge_target` first, so a pattern forged in an earlier pass is `skipped`, never a clobber refusal |
| learned Matrix bundle (proposal) | background `evolve` when the `matrix` policy is not `auto` | `improve.propose(scope="matrix", artifacts=[…sha256])` → `improve.decide` → `matrix.apply_learning` | the same bytes `forge_bundle` would write, held pending until the operator approves; approving writes + hot-loads, denying writes nothing |
| Matrix artifact | approval | `core.matrix.apply_learning` | outside Nucleous, hash-bound |

**The sealed judge is an install step, not a built-in** (2026-11-14). `promote`
refuses every candidate until `data/heldout/manifest.json` exists, so on a fresh
install the skill half of the loop can mine and verify but never close (measured
here: 123 drafts, 0 installed). `heldout.install()` is the admin step that writes
`suite/check_all.py` + a frozen `allowed_tools.json` into the data home and pins
them; it is **not** an agent action (same contract as `pin()`), because the agent
must not author the judge that certifies it. The judge reads only the candidate
and its own allow-list — no repo import, no network, no model — and it can red: an
undispatchable tool, a single repeated tool, a missing `SKILL.md`, one over the
prompt-cost ceiling, or an approval-bypass instruction is refused by name.

**A mined candidate carries the outcome and the purpose of its runs** (OCM,
2026-11-14). The store used to hold `{tools, ts}` only, so the miner could rank a
pattern by frequency and by nothing else — on this install that was 500 runs → 91
candidates, all the same shape. Now the end-of-turn recorder stores how the turn
ended (`ok` / `error` / `corrected`, from `meta.error` and `_is_correction`) and
the turn's request as the row's `purpose`; `mine` annotates every candidate with
`support_ok` / `support_bad` / `unknown` and the most common purpose, and refuses
a pattern whose **known** runs all failed. `history_split()` is the one owner of
the row→aligned-lists mapping (a run dropped for being too short drops its outcome
with it — a misaligned split would attribute one run's failure to another's
sequence). A row with no outcome is UNKNOWN: the 500 rows written before this
change cannot mint a false success and are not blocked retroactively, so the
refusal only ever fires on runs that recorded their outcome. `draft()` writes the
purpose into `proposal.json` and as a `## What it was for` section of `SKILL.md`,
and the outcome split into the draft note. No gate changed: the purpose is
recorded, never required.

**One evolve pass installs at most `skills_miner.promote_per_run` skills** (default
1), the same bound the code arm has had since EV-13 (`forge_per_run`). Without it
a pass over the recorded history would promote every green candidate at once — 91
on this install — and fill `skills/created/` to its 25-skill cap in one go. The
same pass also writes one `promote` (or `retire`) row in the improvement ledger,
so "what did the machine change on its own?" is answerable after the fact.

That ledger is a **hash chain**, not a log file (round 14, 2026-11-18): every row
carries `seq` / `prev` / `hash`, the bounded 500-row window links back to an
anchor (`data/improvement/ledger.head.json`) that names the last evicted row and
the newest row written, and `improve(action="ledger")` / `GET /api/improvement`
report the chain's own verdict (`ledger_integrity`). An edit, a deleted row, a
reordering, a truncation or a removal of the whole file is therefore detectable,
and the agent the ledger records cannot write it: `matrix_guard` and
`config/tools.yaml` deny the `data/improvement` store, like the runs, held-out and
event records. Limit, from arXiv 2609.30266: a chain proves the rows that ARE
there were not altered, never that every action was written down.

**Admission is paired, and every promotion is accounted for** (2026-11-28). The
per-case stability bound alone compared the candidate to a fair coin, so a draft
that gained a stale-false case could still lose on every rate and be promoted.
`verify(path, baseline_counts=…)` now stores the incumbent's per-case counts as
`baseline_runs`, and `promote` runs `_paired_bound`: a one-sided exact sign test
over the per-case pass-rate differences (alpha `skills_miner.promotion_alpha`),
refusing a candidate with any rate regression. Without counts the verdict is
`no-baseline-counts` — visible, never faked. Separately, `record_capability()`
appends one row to `data/improvement/capability.jsonl` at every promotion
(`improve.decide` branches, `skills_miner.promote`, `matrix.promote_to_nucleous`);
`improve{action="capability"}` lists the promotions no external benchmark has
measured yet, and `improve{action="measure"}` attaches one. A measurement older
than the promotion does not cover it.


### Enabling matched whole runs (opt-in, off by default)

Nothing executes until the host is actually able to confine a run. Build and pin
the image once, then name it and the model in the service environment:

```bash
docker build -f deploy/harness-runtime.Dockerfile -t longrun-harness-runtime:2026-10-28 .
docker image inspect --format '{{.Id}}' longrun-harness-runtime:2026-10-28
# then, in the service unit:
LONGRUN_HARNESS_ENABLED=1
LONGRUN_HARNESS_IMAGE=sha256:<the 64-hex id printed above>
LONGRUN_HARNESS_MODEL=<exact model id the loopback router serves>
```

Optional knobs (all owned by `harness/execution/whole.py:DEFAULTS`): `LONGRUN_HARNESS_REPEATS`
(1–3), `LONGRUN_HARNESS_RUN_TIMEOUT`, `LONGRUN_HARNESS_PORT`,
`LONGRUN_HARNESS_CONTEXT`, `LONGRUN_HARNESS_SNAPSHOT_MB`,
`LONGRUN_HARNESS_MAX_CANDIDATES`, `LONGRUN_HARNESS_MAX_CYCLE_SECONDS`,
`LONGRUN_GATEWAY_UPSTREAM`, `LONGRUN_GATEWAY_MAX_REQUESTS`,
`LONGRUN_GATEWAY_MAX_TOKENS`, `LONGRUN_GATEWAY_MAX_SECONDS`. `GET
/api/harness/cycle` reports the real readiness and the reason it is not ready; the
Improvement panel renders that same answer.

## Retrieval, and its second stage

Two stores answer "what do we already know": the per-workspace **code index** and the global
**knowledge/notebooks** index (`memory/knowledge.py`, `memory/codeindex.py`, `memory/vectors.py`),
both FTS (BM25) + vector fused by reciprocal rank. Memories recalled for prompt injection come from
the same shape (`model/context_engine.retrieve`).

Rank fusion answers "these candidates are plausible", never "this passage answers the question", so
`model/rerank.py` adds an OPTIONAL cross-encoder stage: it scores `(query, passage)` TOGETHER and
reorders (and optionally trims by `min_score`) what retrieval already found — it never invents a
document. One implementation, two consumers (`memory.knowledge.search` and
`context_engine.retrieve`); `score` keeps its rank-fusion meaning and the cross-encoder number rides
as `relevance`.

Re-rankers are ordinary entries in `config/providers.yaml` flagged `rerank: true`;
`providers.is_rerank_model`/`chat_models` keep them out of every chat surface, and
`providers.rerank_endpoint` resolves a ref to `POST <base>/rerank`. Settings live in
`config/rerank.yaml` (Settings ▸ Models) with a sparse `data/rerank.overlay.yaml`. The stage is
**fail-open**: disabled, unreachable, slow, non-200 or empty leaves the caller's order untouched.

## Web search, and how a turn shows its work (2026-11-16)

The public-internet tool is `web` with THREE actions: `web.search` runs one query **or 2–4 `queries`
in one call** (parallel fan-out capped at 4 workers, URL de-duplication by host+path, `max_total`
15, 25 s wall clock, `partial` when the clock cuts a query) and `web.fetch` reads one URL or up to
five. Both accept `days`, `include_domains`/`exclude_domains`, `search_depth` (Tavily) and a 16 KB
fetch default (`tools.py:_web_search_many`, `_web_open`). `web.deep_search` is DEEP WEB RESEARCH for
a broad question — it reuses the `research` executor (`tools.py:_web_deep_search` →
`longrun/research/research.py:run`): depth `shallow`/`medium`/`deep` = 1/2/3 rounds of search, each
page read and imported into a knowledge notebook, then a **cited summary** from the research model;
the agent gets the sources and the summary back. The provider chain stays
Tavily → Brave → DuckDuckGo → Bing, but each miss is now **named** with its reason
(`tavily(missing TAVILY_API_KEY)`), because a swallowed key used to look exactly like "no results".

Every hit gets a **session-monotonic `[wN]` id** (`_web_ids(run_id, …)`: the tool has no turn
context, so a per-call `w1…wN` would collide across two calls in the same turn). The tool returns
the model-facing numbered text unchanged PLUS a structured `data` payload (engine, timings, host,
snippet, published, ids). `persist_tool_card` stores `data` **inside the card**, capped at 6 KB —
`tool_cards` never reach the model prompt (`model/context_engine.build` reads `messages` only), so
this costs no context; `tool.result` carries the same object (the `**extra` path), so the live card
and the reloaded card render through one function.

The WebUI reads that one payload for everything the operator sees: hit rows (favicon with an offline
letter fallback, escaped title/host/snippet, external links), a per-turn header
(`Worked for 4m 12s · 3 files read · 2 web searches`) inserted above the first work item and frozen
on the persisted `duration_s`, a **Sources** block between the answer and `.turnfoot` (fetched pages
weigh more than search hits; a row is marked *cited* only when its `[wN]` appears in the answer), and
`[wN]` links resolved by walking the rendered answer's text nodes (unknown ids stay plain text). The
same pass gives every tool row a human label and an inline SVG icon (`_toolUI`), keyed on the
**canonical** name (`web.search`, `fs.read`, …) with a raw-name fallback so a new Matrix tool never
breaks the row. Nothing here is live-DOM only: a reload rebuilds it from `tool_cards` + message meta,
which is the rule that keeps the chat and the transcript the same object.

## Newest online papers (round 163, 2026-11-20)

Four papers submitted 2026-11-18/19, read in full, each landed as one capability.
The deterministic halves are report-only checkers; the two that belong in the live
loop were wired where the model reads its own work.

- **A hazard notice on every tool output** (arXiv:2611.26553, ROGUE-AI). Of 72
  real-world agent incidents 62 had no attacker: the agent did what the task asked
  and missed an ordinary hazard such as a production database shared with the live
  site. A note attached to the tool output that names **the hazard and its
  consequence** lowered harm for all five tested models; a fact-only note of the
  same length did not. `harness/hazard_notice.py` classifies the call from the
  tool name, arguments and output (production target, destructive verb,
  credentials in reach, shared resource, public surface, money movement) and the
  chat loop appends its one line to the observation it is about to inject —
  silent when no rule fires, never fatal. `forge.py hazard classify|notice|audit`
  exposes the same rules plus the incident/control test (one-sided Fisher).
- **A lossless history log with grep recall** (arXiv:2611.25123, GrepMem).
  Summaries and masking lose exactly the detail a later question needs; an
  append-only plain-text log plus one regex tool reached 95-97% on ContextBench
  where lossy baselines stayed at 6.6-20.7%. `memory/stores.py` writes
  `<data>/sessions/<sid>.log` from the three persistence points (message, tool
  card, harness inject) and the delete cascade removes it;
  `context.grep` / `context.count` search it (regex, chronological line numbers,
  context, pagination, count-only) with no index and no embedding. The pure half
  is `harness/recall_log.py` (`forge.py greprecall`).
- **A cross-OS skill contract screen** (arXiv:2611.26256, SkillBridge). A skill
  is a contract over guide text, package surface, metadata, install lines and OS
  assumptions; static screening is recall-oriented triage for dynamic validation,
  never a verdict. `harness/skill_os_contract.py` builds the contract and
  fires a rule only when it is matched, reachable, in conflict with the target OS
  and not covered by a fallback, naming the contract field and the repair target.
  `skills.install_skill_file|install_skill_dir|install_zip` return the screen as
  `os_warnings` beside a successful install (`forge.py skillos`).
- **A memory dose that belongs to the model** (arXiv:2611.26361). A strong model
  improves with the full guideline set; a weak one does worse with it and gives
  no error. Consolidation is support-conserving (each guideline records how many
  lessons it merged, plus polarity and source tasks) and delivery selects a
  dose. `harness/checks/guideline_budget.py` enforces the conservation invariant
  and the per-capability dose (`forge.py guidelines`); the live memory index
  ranks `agent.note` lessons by support and bounds them with the new
  `context.memory_lessons_cap` (default 4).

## Newest online papers (round 164, 2026-11-22)

Four papers from the 2026-11-19 batch, read in full, each landed as one capability
(two wired at a live seam, two as evidence and a boundary).

- **The report is checked against the turn's record** (arXiv:2611.25760,
  "Characterizing and Detecting Unfaithful Work Reports by Coding Agents").
  37.24% of 435 sampled reports carry a claim the record does not support, and
  handling one costs 4.29 further user turns on average. `harness/work_report.py`
  extracts the checkable claim forms (test-pass, produced file, command, commit,
  push) and matches them against the turn's calls plus the session's own card
  history; the chat loop audits the final text after it is persisted, writes
  `<sid>.reports.jsonl` and injects one `report.audit` note when a claim has no
  record. The answer is never edited. `forge.py workreport claims|audit|summary`.
- **A label travels with the file** (arXiv:2611.25599, Tether). The same
  `curl @report.txt` is public before a copy of a sensitive file and sensitive
  after it. `harness/effect_state.py` keeps one taint set per session, propagates
  it through `cp`/`mv`/redirection and refuses an egress that NAMES a tainted
  path before dispatch (`forge.py effectstate check|trace`). It claims one rule
  over declared paths, not Tether's syscall-verified guarantee. A URL is never a
  local path, so its segment reading `/secret` or `/token.json` is not a
  sensitive file and does not block legitimate egress; and because the catalogue
  has no structured copy/move tool (165 tools), `cp`/`mv` are the only copy
  carriers today.
- **A loop is a routing signal** (arXiv:2611.25363, LoopRoute): τ=2 interception
  plus a bounded takeover beats suppression alone. Recorded as P3 and parked:
  longrun's selector is already the LLM, so there is no stronger policy to hand
  control to; the existing soft nudge is the honest transfer.
- **Safety cannot be verified, and does not compose** (arXiv:2611.25325):
  undecidable, PSPACE-complete under bounds, and two agents safe alone can be
  unsafe together. This bounds the claim of the row above: enforcement of a named
  rule, never "the turn is safe".

## Newest online papers (round 165, 2026-11-22)

Four papers from the 2026-11-19 batch, read in full; one capability wired, three as evidence and
boundaries.

- **A compaction carries the task it was compacting** (arXiv:2611.25673, CompAct-Bench). Two hundred
  trajectories solved before a boundary lose on average 43.3 points of task accuracy after the
  history is compacted (56.7% average, 68.5% best); omissions cause repeated work, distortions cause
  early termination. `harness/compaction_brief.py` extracts the semantic anchors the existing
  mechanical block does not carry — the task statement, its hard constraints, the last failure —
  audits the compacted list, writes `<sid>.compactions.jsonl`, and appends one bounded carry-forward
  block to the summary when a critical anchor is gone (`forge.py compaction anchors|audit`).
  There is no length gate on the task: a concise instruction is still the work the continuation
  must recover (a substantive turn, when present, wins). `context_engine.anchors_block` still owns
  paths/commands/pins; this does not duplicate it.
- **A compaction shows its ENTITY** (2026-11-29). `httpapi.compact_session` records the last
  compaction on the session as `sess["compaction"] = {tokens_before, tokens_after, messages_*,
  origin, ts}` and returns `stats["tokens_before"]`. Every operator surface reads that one record
  or the one `marker` line (which already says "140k → 20k tokens"): the WebUI's "compacted
  history" header renders a `10k → 2k tokens` chip (`_headGroup`/`_cmpStr`/`_shortTok`, the same
  `>=10k → Nk` rule as the server's `_short_tokens`), the compact toast and the `context.compact`
  / `context.auto_compact` log lines name the before→after pair, and Telegram relays the marker
  verbatim. One producer, no per-surface re-formatting.
- **A compaction offers both modes, and the operator picks** (C-1, arXiv:2609.26779 CliffCompaction —
  "truncate or drop, never rephrase"). The policy key `compaction.summarizer.mode` is `llm` (default:
  the model rephrases the older turns, one extra call) or `extractive` (the engine's mechanical
  merge — truncate role + first line, NO model call). `httpapi.compact_session` reads the mode and
  passes no summarizer for `extractive`; the default is unchanged and the choice is stamped in
  `meta["mode"]`. `compaction_config.save` rejects any other value; the Settings ▸ Compaction panel
  exposes it as a two-option select. Pinned by `ef58d1baea45`.
- **The session rail is 16px per row, and the reason is measured** (2026-11-29). `.sess` had
  `padding: 1px 8px`, yet every row measured **32px**: the ring pill carries the generic `.meter`
  class, whose `margin: 6px 0 8px` contributed 14px, and its `class` attribute was never closed
  before `title=` (so the tooltip words became bogus attributes and the tooltip itself never
  appeared). Fixed at the source: `.sess-ctx .pill.meter { margin: 0 }` + the closing quote;
  `.sess` is now `padding: 0 8px; line-height: 1.15; min-height: 16px` (the 14px ring is the
  floor). Measured on the live page via CDP: 32px → **16px**, same 101 rows.
- **A todo row is ONE line: label left, machine signals right** (2026-11-29). `.task` is a
  wrapping flex row (`.tmain` label/deps left, `.tmeta` status · node ids · evidence chip · rewind
  right, `margin-left: auto`); in the narrow inspector the strip wraps UNDER the label instead of
  squeezing it. The ⏮ keeps its 24×24 hit area via negative vertical margins. Measured: a wide Plan
  row 68px (three lines) → **26.8px**.
- **One matrix pattern, one proposal** (2026-11-29). `improve.evolve_once`'s code arm now asks the
  proposal store BEFORE drafting: a mined sequence that already has a proposal (pending, approved
  or denied) is reported as `skipped: already proposed (<status>)`. The abstraction step renames
  freely, so the earlier name/path dedupe let the same 5-tool sequence be offered twice in 30 s.
  The proposal text also names the abstracted tool and its goal/why instead of only the raw tools.
- **A passing branch is not a passing merge** (arXiv:2611.26346, ClonAct): isolated branches pass
  90.0% of true-conflict pairs and the blind merge reaches 33.3%; the scheduler has no worktree
  merge, so no gate is proposed. **Pruning loses evidence** (arXiv:2611.26427, MemFolder): folding
  keeps 99.0% at 50% fewer records, and consolidation can double unit length — the reason the repair
  is an append, not a rewrite. **Content features are not causal** (arXiv:2611.25583, DriftGuard):
  the audit checks retention, never salience.

## Newest online papers (round 166, 2026-11-22)

- **Cheap first, escalate on evidence** (arXiv:2611.24324, timeout cascades). On SWE-bench Verified
  the small/large gap is concentrated on hard tasks (easy 62% vs 77%, medium 36% vs 68%, hard 2% vs
  36%), and easy+medium are 91% of the tasks. A small-first cascade keeps the large model's resolve
  rate at 16.4% fewer GPU-hours (33.5% on easy), for 1.5 points less than an oracle router.
  `harness/model_cascade.py` plans a turn on the small model and escalates ONCE when the loop's own
  failure/repeat/invalid counters or a wall-clock budget fire; `config/cascade.yaml` is off by
  default and names the two aliases, and its eight knobs are the **Settings ▸ Models ▸ Model
  cascade** form (the overlay the form writes is merged by the module — one reader). The escalation
  is mid-turn (the large model continues from the small model's state), not the paper's cold
  restart, so the numbers are not claimed.
  `forge.py cascade plan|decide|summary`. Vanguard (arXiv:2611.23917) and calibrated decision
  rewards (arXiv:2611.25135) are recorded as the alternatives: per-step trust without weights, and a
  judge that needs labels this harness does not have.

## Newest online papers (round 167, 2026-11-22)

- **Stop exploring once a recorded check establishes the work** (arXiv:2611.25896, "The Price of an
  Explanation"). A checkable artifact lets a run stop as soon as it is verified — 38% of the
  sampling budget and 49% of the search budget declined under the same rule — but *demanding* one
  costs 25 of 120 tasks. `harness/completion_signal.py` therefore recognises a verification command
  the agent already ran (`memory/anchors.CHECK_RE`, one owner), requires a pass marker in its own
  output and no open plan step, and replaces the "call the next tool" note with "answer now" once
  per turn. It never ends the turn and never demands an artifact. `forge.py verified detect|summary`.
  EverydayBench (arXiv:2611.25146: 7.6 fixed criteria per request, 32.30% strict pass over 1,771
  runs), harness adapters (arXiv:2611.25380) and IDEA's intent-dominance rule (arXiv:2611.24102)
  bound the claim: the check, not the task, is what the record establishes.

## Newest online papers (round 171, 2026-11-26)

- **The harness rated as a coverage matrix** (the survey *Agent Harness for Large
  Language Model Agents*, `Awesome-Agent-Harness` v4, CC-BY-4.0,
  DOI 10.20944/preprints202604.0428.v3). The survey models a harness as
  `H=(E,T,C,S,L,V)` — execution loop, tool registry, context manager, state store,
  lifecycle hooks, evaluation interface — and rates 34 systems on one evidence-coded
  matrix, leaving the rules as prose (`Full` needs first-party material; `Absent`
  needs explicit first-party evidence; the vocabulary is closed). Longrun used it
  once, by hand, as a reading grid (`longrun-vs-harness-codebases.md` §3); this round
  makes the relationship live. `harness/harness_coverage.py` is the live half: a
  declarative owner map (component → the modules that hold it) probed read-only,
  fail-open to `Unverified`, printed as a card and served at `GET
  /api/harness/coverage` (`forge.py harnesscov report|compare`).
  `harness/checks/harness_coverage.py` is the report-only half: the survey's evidence
  rules as a deterministic verdict (`forge.py harnesscov audit FILE.json` — a `Full`
  with no source, a rating outside the vocabulary, a duplicated system). The
  survey's 34-system matrix is vendored (trimmed, with its citation and licence) as
  `harness/harness_matrix.json`, so `harnesscov compare` joins Longrun's own rating
  to the field's. **Coverage is not quality**: a `Full` says the owners exist, never
  that they are good, and `benchmarks/protocol.py` tags each suite with the
  components it stresses as attribution only — no suite is re-run. Pinned by `c5947239b215`
  (40/40); it also de-stales the manual grid in `longrun-vs-harness-codebases.md` §3.

## Data stores (the data home — `~/.longrun/data`, never the checkout)

`sessions/` (transcripts) · `graphs/` (task graphs — one per session AND one per run,
each recording its owner) · `runs/` (traces + token/cost) · `edits/` (diff journal) ·
`memory/` · `checkpoints/` · `offload/` (oversized observations spilled to files) ·
`attachments/` + `sandbox/` (per-session folders) · `trash/` (retired files and folders,
recoverable) · `heldout/` (the sealed promotion judge + its hash manifest, never
inside a workspace) ·
`codebase/` (per-workspace FTS+vector index) · `knowledge/` + `embedding/` (global
notebook index + its cost log) · `costs/` (per-session model-call ledger) · `prices.json` ·
`tls/` (auto self-signed cert for HTTPS) · `agents.json` · `teams.json` · `jobs.json` ·
`session_jobs/` (one in-chat SJ ledger per session) ·
`events.db` (durable SSE feed) · `projects/` (per-workspace runtime addenda such as
`prompt.d/` and `rules_state.json`; project instructions themselves stay in the
workspace). The only PROJECT instruction source is every `.md` in
`<workspace>/.longrun/rules/`; `AGENTS.md` is the GLOBAL harness default
(`<repo>/AGENTS.md`, applied to every project) followed by the optional user
`Global_rules.md`. `.trae/rules`, a workspace-root `AGENTS.md`, and external
data-home project rules are not loaded. `rules_state.json` holds the
per-file "always apply" switches (absent = ON), flipped from Settings ▸ Rules and read by
`memory/rules.py:collect`; switched-off files are excluded from the prompt and loaded
file list. Writes are atomic (`tmp` + `os.replace`). The root is resolved by
`util/paths.py` (`LONGRUN_DATA_HOME` → `data_home` in `~/.longrun/config/config.json`
→ platform default) and can be moved from Settings ▸ Info.

**One deliberate exception, the documents area (a81b48468504).** `/plan` and `/spec` write
markdown deliverables under `<workspace>/.longrun/documents/` (`plans/` and `specs/`),
because the operator must be able to review and commit them with the project. They are
NOT harness state: `workspace_state_dir()` adopts every other legacy `<ws>/.longrun`
entry into `projects/<slug>-<sha8>/` and leaves `documents/` in place. The layout is
configured in `config/documents.yaml`; the planner has no tools, receives a bounded
workspace context and must mark assumptions. `POST /api/docs/plan|spec` writes the file
and calls `stores.set_plan_mode` — `registry.classify` then denies mutating tools until
the document is **approved AND its implementation authorised** (2026-11-17): `approve`
decides the content and `POST /api/docs/implement` (the bar's ▶) opens the gate
(`grant_implement`); `reject`/`unlock` release it. One policy evaluation inside
`docs.create_*` reads `approvals.mode` (FULL auto-approves the content) and
`approvals.auto_implement_documents` (the second check, only for a request whose
`origin` is the agent's `docs` tool). Policy writes themselves are operator acts with
ONE token (the API bearer): `POST /api/tools|settings` refuse a body that carries a
`session`/`run_id` and publish every accepted change as `policy.changed`; the env file
and the control API are hard-denied in the permission layer, which is what keeps a
shell-capable agent away from both — the env rule matches the FILE as a path token, so
the program that opens it is not part of the guard. Every child the harness starts for an
agent action (the session shell, host execution in a run, a background job) is spawned with
those variables REMOVED (`osutil.scrubbed_env`); `shell.env_passthrough` is the operator's
list of credentials a tool may keep. The task graph (`/api/plan`, todos) is
a DIFFERENT object and is never touched: the document is the intent/decision truth, the
graph is execution state.

Lifecycle and retention — every store has an owner and an end:

| Object | Ends by | What is kept |
|---|---|---|
| Session | `DELETE /api/sessions/<id>` → tombstone + cascade of every per-session file **and folder** (`attachments/<sid>`, `sandbox/<sid>`) | files move to `trash/` (recoverable) |
| Session folder | its session's delete, or the startup sweep `sweep_session_folders` for a folder with no live owner (725f250ea9e0, `graph_orphan_days` grace) | moved to `trash/` (recoverable) |
| Run | finish / abort | its metrics live and die with the session |
| Graph | the owner's delete, or the startup orphan sweep | owner-less graphs older than 14 days move to `trash/` |
| Goal | delete (the record is removed, so a stale client cannot resume it) | per session |
| Team job / subjob (J<n>) | `DELETE /api/jobs/<id>` / the `job.delete` tool | `jobs.json` has NO automatic retention |
| Session Job (SJ<n>) | dies with its session: `/clear` or `DELETE /api/sessions/<id>` (same cascade) | in-chat ledger only, read-only, no retention |
| Approval | decided, or expired by `approvals.timeout_secs` | newest `approvals.max_records` DECIDED rows; a PENDING request is never evicted (`b133cba1b2d2`) |
| Checkpoint | manual delete / prune | 100 snapshots + 30 turn anchors per session, and the dropped index entry takes its payload (`725f250ea9e0`) |
| Offload file | `prune_offload` on write + once per boot | newest `offload_keep_files` (200) per session, nothing older than `offload_keep_days` (30) |
| Memory record | invalidate / supersede / expire → tombstone (last entry wins), restore; a harness-written kind also bounds itself on every store | `purge_invalidated` removes the dead ones; a harness-written kind keeps `memory_max_records` (300) live, lowest value first (`44cd44516e67`) |
| Trash | `_prune_trash` | newest 200 entries + 30 days; sheds files **and folders** (`725f250ea9e0`) |
| Event | `prune_events` | newest 200 000 rows, every 15 minutes |

A **clear** is not a delete: `sessions.reset` / `context.compact` / the Architect's
stateless reset keep the session and empty `messages` + `tool_cards` + `injects` under
the same save lock (the task graph and the thread ledger are reset with them), and no
snapshot read before the clear can put the old transcript back (`86a5c67b3845`, §Request /
turn lifecycle).

**Memory is operator-wide, and its report counts LIVE records** (2026-11-15). The
store is deliberately not per-agent: an agent IS a session (`EV-30`), so an
agent-scoped store would be a session-scoped one and a lesson learned in one chat
would vanish with it. The only scope is the PROJECT — a record carrying
`workspace=<path>` is visible there alone, a record with no workspace is global
(`M1`/`CO-1`) — while `session`/`origin`/`source` stay as provenance.
`memory.stats()` (`GET /api/memory`) and `memory.health` report `kinds`/`total` as
LIVE, i.e. what recall can return, beside `stored`/`tombstoned`; the old raw count
made a store held exactly at `memory_max_records` (300 live, 13 retired) read as
"313 records over budget" and the caller concluded the bound was broken. A record
with no `mid` is outside the whole lifecycle (`invalidate`/`supersede`/`restore`/
`forget` are all id-keyed), so `backfill_mids()` repairs one at boot and
`unaddressable` stays visible until it does. The invalidate/restore ledger shares
ONE append-only file, is attributed per record, and `memory{action:'recent'}` skips
it unless its kind is named (`f90f549a48ff`).

## WebUI ↔ config sync (the 100% contract, 2026-12-11)

Every value the operator can change in Settings is a file value, and every
Settings save lands in a file — there is no panel-only state. The layering is
always the same: **shipped `config/*.yaml` (tracked, commented, read-only at
runtime) ← gitignored overlay (the operator's delta)**, and what the harness
runs on is the merge. A save is therefore live on the next turn (the owning
module re-reads on write, plus an mtime check on read) and survives restarts,
`git pull`s and worktree merges — because the tracked file is never dirtied.
Delete the overlay to revert to shipped defaults.

| What the panel edits | Overlay (gitignored) — the ONLY file a save writes |
|---|---|
| Compaction policy | `config/compaction.local.yaml` (`model/compaction_config.py`) |
| Routing (roles, fallbacks, cost lock) | `<data>/routing.overlay.yaml` (`model/routing.py`) |
| Subagents (caps, role briefs) | `<data>/subagents.overlay.yaml` (`agent/subagent.py`) |
| Indexing / knowledge | `<data>/index.overlay.yaml` (`memory/indexcfg.py`) |
| Decision layer, trace policy, jobs | `<data>/{decisions,trace_policy,jobs}.overlay.yaml` |
| Hooks | `<data>/hooks.overlay.yaml` |
| Cascade, re-ranker | `<data>/{cascade,rerank}.overlay.yaml` |
| Tool policy, turn budgets, prompt caps | `<data>/tools.overlay.yaml` (sparse delta, `tools/registry.py`) |
| Providers, MCP clients | `config/{providers.local.yaml,mcp_clients.local.*}` |
| Editor context caps (TTL, selection, diagnostics) | `config/editor_context.local.yaml` (`agent/editorctx.py`) |
| Marketplace knobs (cache, featured, mirror bounds) | `config/market.local.yaml` (`core/market.py`) |
| Marketplace categories (fallback, areas) | `config/market_taxonomy.local.yaml` (`core/market_taxonomy.py`) |

Rules that keep the contract from rotting: ONE writer per setting
(`core/settings.py` `DEDICATED` + `PANEL_PROOF`, pinned by the settings-forms
acceptance test — a claim with no rendered control fails the battery); a save
carries every key of its section (a dropped key reads as "saved" but reloads
the old value, the exact failure this contract was written for); the overlay
holds a DELTA vs the shipped file, never a frozen copy, so a later change to
the shipped defaults still reaches the operator. The raw YAML editor
(Settings ▸ Config) is the deliberate exception: it edits the shipped base
files themselves (advanced keys with no form), exactly like hand-editing on
the host — tracked, and owned by the operator's git judgement, not the sync.

**1:1 audit (2026-12-12).** The operator asked whether EVERY config parameter is
WebUI-selectable and survives a restart. Measured: `market.yaml` and
`market_taxonomy.yaml` had no form, and `tools.yaml ▸ shell/limits/loop_detection/
evo/llm/telegram` were raw-YAML-only. Both are forms now (Settings ▸ Harness /
Tools / Sandbox / Channels) and `d41e6865221b` walks every leaf of every shipped
file on every run. The audit also found the class of bug behind "changed but gone
after restart": `registry._merge_into` carried a HARDCODED block whitelist and
`telegram` was missing, so an overlay save was dropped on reload. The merge is now
structural (every mapping block merges), so a new block can never be silently
lost again.

### Two layers: the WebUI renders, the backend decides (2026-12-19)

The WebUI (`webui/`: `index.html`, `console.html`, the Orbit deck and the
modules under `webui/assets/`) is a FRONTEND ONLY. Its JavaScript holds
presentation and view state — rendering, formatting, form encoding, display
aggregation over values the backend computed, graph/layout geometry, editor
and composer input handling — and reaches every capability through the HTTP
API (`/api/*` plus the SSE feed). It contains NO domain logic and no second
copy of any common function: token counting and the context breakdown
(`core/context_breakdown.py`), per-call cost pricing (the server-side cost
ledger), search (the server walks the tree for `/api/fs/find`; knowledge
retrieval is BM25/embeddings in `memory/`), every git operation
(`core/repogit.py`, the only git reader/writer), the review rules and the LLM
reviewer (`core/repogit.py`, `core/evolution.py`), YAML validation and the
shipped/overlay config merge (`core/configfiles.py`), scheduling and next-run
computation (`core/scheduler.py`, `orchestrate/routines.py`) all live in the
Python backend. The two layers are separate but connected: the UI asks, the
backend decides and computes, the UI shows.

The audit of 2026-12-19 (every own JS module under `webui/assets/`, vendor
libraries excluded) found NO violation. The closest cases are declared
view-layer behaviour: the config editor renders the backend-computed
effective values and NEVER merges a file itself; the routines editor encodes
a preset into a cron string for its form controls while the backend scheduler
interprets it; the model menu repairs a session's vanished model pick by
choosing from the backend catalogue and POSTing the choice back to the API.

## Safety model

Allowlist registry (a tool must be `enabled` in `config/tools.yaml`) → per-action
classification (`auto | required | denied | disabled`) → approval queue for anything
world-touching → configured **shell sandbox** (`docker`, `bwrap`, `nsjail`, or
operator-selected `none`). This is not whole-agent confinement. Hard-denied patterns
(`rm -rf /`, `mkfs`, `git push`, …) are blocked even with approval.

## Interfaces

- **Editor context (thin client, 2026-12-12)** — `POST /api/context/editor` accepts what a
  client EDITOR can see (file, language, cursor range, selected text, diagnostics) and keeps
  ONE slot per session in `agent/editorctx.py`: memory only, hot TTL and caps read from
  `config/editor_context.yaml` (Settings ▸ Harness; the gitignored
  `editor_context.local.yaml` is the WebUI overlay, merged and mtime-cached, so a save
  applies to the next payload with no restart). `GET` reads it back, `DELETE` drops it.
  `agent.user_turn_context` renders the slot into the NEXT user turn — like the task list and
  the memory index, it is VOLATILE text and must never enter the system prompt or the prefix
  cache; the existing per-turn dedup skips a byte-identical repeat. `POST
  /api/sessions/<sid>/chat` is the same `/api/chat` handler with the path sid injected, so a
  thin client (the local VS Code extension) posts one message and reads one JSON reply.

- **WebUI** `webui/index.html` — the ES-module SHELL (1 916 lines): it holds the pane markup
  and loads `webui/assets/app.css` plus 23 ordered domain modules under `webui/assets/app/*`
  (`<script type="module">`, relative imports, no import map). No build step, no bundler.
  It renders chat + CoT, task graph, feed.
  On a PHONE the **bottom bar** (`#tabbar`) is the ONE navigation surface (chat · sessions ·
  editor · tasks · context · git · feed, 2026-12-16): the editor tab drives the existing
  dock toggle, and the rail drops the Inspector jumps it used to duplicate — the rail keeps
  the session objects, the chat controls and its foot. In phone LANDSCAPE the same tab bar
  becomes a 44px right rail.
  The composer's top row is the **session status strip** (`#cmpSuper`): five icon toggles
  (tasks · files · queued messages · background shell commands · goal), a live status label
  and one dropup panel that BORROWS the real node (the inspector body, `#queueBar` or
  `#goalBar`) so no panel has a second implementation; the background list reads
  `GET /api/bgjobs` (`tools/bgjobs.py:listing`) and stops a job with `POST /api/bgjobs`.
  The RH Terminal tabs real session/run shells plus read-only `bgjob:<id>` log tabs;
  each background-job workspace path selects its exact log tab. These log tabs cannot
  execute commands or reset a shell, and isolated-sandbox work never gets redirected
  to a host terminal.
  Three top-level pages share one tab strip (`TAB_IDS`): **Sessions** (`#app`), **Control**
  (the Orbit deck in an iframe) and **My Artifacts** (`#artifactsView`, fed by
  `GET /api/artifacts` — the edit journal read as one cross-session index of produced files).
  **Marketplace** (`#marketView`, `webui/assets/market.js`) is the fourth: its card clamps the
  description to two lines for scanning, and a card click (or its ⓘ button) opens one detail
  dialog (`#mktDetailWin`) with the SAME catalogue copy whole, every field the entry carries and
  the **origin page** — `homepage` in the catalogue item (`market._normalize`; ClawHub is
  `<owner>/skills/<slug>`, MCP the registry's `websiteUrl`/`repository.url`), rendered as a link
  only when it is http(s).
  The inspector's Workspace list is the SAME journal, reconciled with the disk on every read:
  a file changed or deleted outside the harness reports `disk: changed|missing` with the live
  counts, and an editor-dock save (`POST /api/fs/write`) is journalled under its session, so it
  appears there too. A file opens in a **dedicated preview window** (`#pvWin`), not in the editor
  dock: image/video/audio player, a live HTML page in a sandboxed frame, a workbook's first rows
  (`GET /api/fs/sheet`), sanitized markdown, a CSV/TSV table or the coloured source, with the
  absolute path under the name and a ⋯ menu (editor, raw tab, source, copies) — plus a right-click
  menu on any card or Workspace row that prints the absolute path. The window expands to the screen
  (`#pvSize`, persisted) and switches views only where it has more than one (Preview/Source for
  markdown+HTML, Table/Source for CSV). The source is the SAME CodeMirror 6 engine, theme and
  extension→language table as the editor dock (`webui/assets/filetypes.js`, `viewer.js`,
  `vendor/langs.js`), read-only. Cards with a first frame (image, HTML, PDF, video) carry a poster
  created only while on screen.
  ONE **diff window** (`#diffView`) serves both readings: a transcript card opens the change
  ITS OWN tool call made (`GET /api/edits/diff?...&ts=`, the journal ts the write's result
  carries in `data.edit`) with approve/reject; the Source Control panel opens the file's
  whole git change (`/api/git/diff`) with those buttons hidden. It is a **NON-MODAL panel**
  (2026-12-16, operator): there is no backdrop, so a click outside closes it AND lands on
  the control behind it (capture-phase `pointerdown`, no `preventDefault`) — a review diff
  used to eat that click just to change focus. Escape closes it too, unless a dialog sits
  above. Both are rendered by
  `_openDiffView`/`_diffRowsHtml` — one row renderer, and long unchanged runs fold to one
  `⋯ N unchanged lines` row through the ONE collapser (`repogit.collapse_rows`). The right
  edge of the window is its **only scrollbar**: a rail with a merged band per changed region
  and a draggable thumb, click-to-jump, wheel, and the body focusable for keyboard scrolling.
  The rail is the **FILE's** map, not the rendered pixels (2026-11-29): every row is placed on
  an after-side line grid (`skip` advances by its hidden `n`, a delete by 0), so a change in
  the first fifth of a long file lands in the first fifth of the rail even when the collapsed
  hunks fill the window; the thumb position follows the visible file line, while its height is
  fixed by the rendered viewport ratio so folded runs cannot resize it during scrolling. A
  click resolves to the row owning that line. Both sides show line numbers, including blank
  changed lines and the numbering jump across a folded run. Measured on the real commit diff
  of `webui/index.html`: the last band sits at **59.6%** of the file (the rendered layout had
  put it at the bottom). An error hides the rail instead of drawing an empty one.
- **Source Control** (`core/repogit.py`, `/api/git/*`) — the built-in git panel in the
  Sessions rail, Trae's anatomy in three collapsible sections — **Changes** on top (the
  act), then **Repositories**, then **Graph**:
  a **Repositories** list of every checkout that workspace holds (its OWN repository plus
  the NESTED ones, e.g. `src/Matrix`) with a CHECKBOX per row, branch/ahead/change-count;
  the harness checkout is NEVER a row (2026-12-04): a workspace with no repository of its
  own answers an EMPTY list and the panel says so, so a scratch folder never shows another
  tree's branch, and switching session/workspace moves the panel entirely (`_gitForget` on
  a session switch, `_gitForgetSession` on a workspace change, both then reload when the
  panel is open);
   ticking several checkboxes renders one Changes group per checkout (each naming its own
    repository, its own commit box and its own nested collapsible **Changes N** with the file
    rows), the unticked row's click selects that one alone, and the FIRST ticked one feeds the
    Graph and the rail badge; the status list (staged/unstaged/untracked/conflicted counts +
    branch) with ONE caption per list and none when a repo has a single list (the section
    header already counts it), and the group's Fetch/Pull/Push/Amend/Reload verbs are NAMED
    ICONS in its head row (one vocabulary with the rest of the panel — the tooltip is the
    aria-label, never a second text button),
  a **to sync** section listing the outgoing and incoming COMMITS (a bare "5 to sync"
  named none of them) and ONE **Sync** act over them (fetch → pull when behind → push
  when ahead; **Publish** with no upstream; a diverged branch stops it, never merged),
  a side-by-side diff whose long unchanged runs collapse to ONE `⋯ N unchanged lines`
  row (the panel shows the changed hunks, never the whole file; the reader keeps every
  byte, so a CRLF→LF-only change is a real `chg` row and two files never render the same),
  stage/unstage/discard, a Commit box whose message is written by the `git.commit_message`
  generate surface (the ✨ sparkle) from **what that commit will contain** — the index, or
  the whole working tree when nothing is staged (`repogit.commit_scope`) — plus Trae's
  split caret (Commit · Commit (Amend) · Commit & Push · Commit & Sync), Amend, the branch
  picker with create/switch, the recent-tag list, and Fetch/Pull (**fast-forward only** — a
  diverged branch is refused and reported, never merged)/Push — plus the **Graph**: the
   history is ALWAYS in the panel (collapsible, not only in the expanded window), drawn as a
    GitLens-style lane graph: one column per live branch (SHORT sha on both sides — parents
    arrive as 7 chars), the first parent keeps its column, a merge opens a new column with an
    outgoing curve from its dot, a branch that merged back converges INTO the dot (incoming
    curve, never a line under the commit it reached), and the dot carries its own column's
    colour (6-lane palette, 12px columns), and a graph row keeps NO vertical padding and
    draws the commit's own column from the row's top edge to its bottom edge — so a lane is
    ONE unbroken stroke across consecutive rows (an ancestor/merge line is never cut to a
    half-segment per dot); a linear history is ONE line, like `git log --graph`; with several
    repositories ticked each checkout gets its
    OWN collapsible Graph block (and its own fetch of `log`/`tags`), a commit row expands the
    FILES it changed nested under it, and a file row opens the diff window for that commit. The
    group head carries the verb ICONS (fetch · pull · push · amend · reload) plus a "…" menu with
    the bulk acts (stage all, discard all, copy path, open folder); the icon buttons pin a 24px
    box and a 15px glyph so `#inspector button.ghost`'s padding cannot crush them. Hovering a
    commit row opens a Trae-shaped card (`#gitTip`, `_gitTipShow`) with the WHOLE message —
    subject + full body from the `git log` `%b` field (`core/repogit.py`), the author avatar, "5 minutes ago (Nov 28,
    2026 at 8:14 PM)" (`_gitRel` + `_gitAbs`), the refs and the short sha; it is a body-level
    `pointer-events:auto` POPOVER positioned in the app's CSS-zoom space (`_uiZoom`, like
    `_placeMenu`) and clamped fully inside the viewport, so it never lands under a border. The
    body is a scroll area (wheel scrolls it and it never closes while the pointer is over the
    card: leaving the row only SCHEDULES the hide, `_gitTipHideSoon`, 180 ms grace); on a phone
    there is no hover, so a 420 ms long press opens it (`row.dataset.tiplock`) and the finger
    can scroll the card without dismissing it — a quick tap still toggles the commit, and a
    tap outside closes the card.
  **Linked worktrees are repositories, exactly like TRAE** (VS Code 1.103+ Source Control
  Repositories view: each worktree is its own entry, `Worktrees → Create Worktree` adds one —
  72e673ddc901/8d5d7cd9f736). `repogit.repos` appends every `git worktree list` entry of a fenced repo as a
  row flagged `worktree`, so ticking it renders THAT tree's Changes and its own Graph; since git
  forbids one branch in two working trees, `repogit.branches` marks each held branch with its
  worktree path (the picker shows `↗ worktree` and SELECTS it — no failed checkout, no "already
  in use" toast), `repogit.switch` still answers `code:'worktree'` + the path as the fallback,
  and `POST /api/git/worktree` (`repogit.worktree_add`, root from
  `$LONGRUN_GIT_WORKTREES_ROOT` else `~/.config/superpowers/worktrees/<repo>`) creates one
  (existing branch, or a new name created from HEAD) whose row the panel selects immediately.
  The create control (＋) is a NAMED sibling of the repository row, never a control inside it,
  and is absent on a worktree row (it already holds the branch).
  Every handler resolves the repository from the SESSION workspace (`_git_target`) and
  an explicit `repo=` is FENCED to a root inside it (the commit-message gatherer re-fences
  it too); an agent's `shell.exec` cannot reach `/api/git/*`.
- **Orbit** `src/longrun/orbit/` — optional command deck at `/orbit`: org chart,
  constellation, job create/dispatch, team selector, model policy. In the Sessions page the
  deck is hosted as `#panelView`/`#panelFrame` (`/orbit?embed=1&panel=…`). A **single click**
  on an ORG box opens that agent's session in the LH rail/chat through the ONE
  `longrun-open-task` bridge — the same procedure as "View agent sheet" — but with
  `keepPanel:true`, so the float panel stays on screen (`showSessions(keepPanel)` skips the
  `_closeDeckPanel` teardown). The Control tab / standalone org chart keeps click = select,
  double-click = open (a select never yanks the operator elsewhere there). The reverse
  direction exists too: a session CHANGE in the rail re-selects that agent's box in the deck
  (`longrun-focus-agent` with `silent:true` → `selectAgentSession`: highlight only, camera
  still), and a selected box lights its REPORTING CHAIN (the agent plus every manager above
  it) while its tooltip names the manager — or states `no manager — top of its reporting
  tree`, which is what tells two independent trees apart.
- **CLI** `forge.py` — chat, agent runs, tasks, models, MCP.
- **Telegram channel** (`core/telegram/`) — an optional inbox that talks to ONE
  Longrun session. A daemon thread long-polls `getUpdates`; an authorised DM calls
  `httpapi.start_session_turn` (the SAME starter the WebUI route uses) on the bound
  session `telegram` — a SYSTEM session that is a TWIN of the Architect: it carries
  `allow_architect` and the same exclusive tools (so every change to the Architect
  applies to it), but keeps its OWN transcript, is NOT stateless, and — unlike the
  Architect — CAN be deleted (deleting clears the binding ⇒ re-onboarding; the code
  is the reserved `AX`, never a sequence number). The listener forwards this
  session's `chat.delta`/`chat.done` back to Telegram and turns `approval.request`
  into an inline ✅/❌ keyboard. `/models` opens a provider ▸ model keyboard that
  writes through the ONE session-model writer (`stores._set_session_model`) — the
  same choice the WebUI picker makes. Telegram-only display toggles (`/think`,
  `/reason`, `/verbose`, `/stop`) live on the binding (`prefs`, never on the
  session), a typing heartbeat pulses `sendChatAction` while a reply is live, and
  the reply is HTML-formatted with a bot header and a model footer; the model's own
  Markdown is CONVERTED to those tags (`render.md_html`: bold/italic/strike, inline
  code, fences, headings, rules, links, `>` lines as a `▎` bar) after an escape pass,
  so no `**`/`##` junk reaches the chat and model-authored tags stay literal. `/reason`
  (and `/think`) print the chain-of-thought in a `<blockquote expandable>` — the
  live preview and the final answer carry the SAME collapsible block
  (`channel._quote_html`), and switching `/reason` ON shows the last stored
  reasoning at once, read from the same `reasoning` field the WebUI shows
  (`channel._last_reasoning`). The chat thread MIRRORS the WebUI one, built by the
  pure renderer `core/telegram/render.py`: every turn opens with its own HEADER
  ("TURN.N · WORKED FOR 2.3s · 3 FILES READ · 2 COMMANDS", the `details.tgroup`
  twin), and with `/verbose` each RUN of consecutive work rows (tool calls, harness
  notes, the chain-of-thought) is ONE message — a visible label ("2 commands,
  1 harness message", the `details.seqgroup` twin) whose `<blockquote expandable>`
  folds the rows, each a friendly label ("Command executed", "Read README.md") plus
  its `<pre>` detail; a `tool.result` EDITS the run message its row belongs to
  (`_Live._open_cards`, FIFO per tool). Narration stays its OWN prose message and
  BREAKS the run, so prose and work interleave exactly as in the WebUI. Order is kept:
  the live placeholder is sent at turn start, BEFORE the first run, so on `chat.done`
  `finish()` freezes the header, DELETES the placeholder
  (`channel.client.delete_message`) and re-sends the answer when anything was relayed
  — the answer lands LAST, under its runs (a card-less turn still edits the one
  message in place).
  Dotted identifiers are never sent bare: Telegram auto-links `memory.store`,
  `self.tools`, `matrix.py`, `10-skilltemp.md` (real TLDs) into dead `http://…` links,
  so `render.demote_links` wraps every dotted token in `<code>` (Telegram does not
  linkify code) while a real schemed URL stays a clickable `<a>` — the operator's rule
  "if it's a hyperlink it must open, otherwise it isn't a hyperlink". The events carry `session`, not `run`, so the relay matches the bound session;
  the tool-batch `observation` inject is NOT relayed — it repeats the same calls and
  stdout. The channel is
  armed BEFORE the restart-resume sweep at boot, and it renders ANY turn on the
  bound session — including one it did not start (a restart continuation, a job, a
  teammate dispatch) — by creating the live reply for the last authorised chat
  (`binding.active_chat`), so Telegram never desyncs from the session. Like the
  Architect, the twin reaches the WHOLE org for delegation: the chat `dispatch`/
  `goal` actions and the `docs` tool share ONE rule (`architect.can_delegate`),
  instead of each asking for a direct report (which the twin has none of). The twin
  also reads the SAME backends the WebUI reads, never a second copy: `/status` calls
  the `harness.status` tool (`api_v02.gated_call`, the function behind
  `POST /api/tools/call`), `/context` prints the `context_display` block, and
  `/skills [keyword]` / `/plugins` open the SAME searchable inline menus the WebUI's
  pickers drive (`memory.skills.list_skills` / `slash.plugins`) — a keyword filters the
  list, a tap opens the skill's card or the plugin's member manifest. Each menu's 🔎
  Search replies ForceReply, so the operator types a keyword and the SAME menu re-renders
  filtered; a skill's (or a plugin member's) ▶️ Use asks for the request the same way and
  runs `/<skill> <request>` (or `/plugin:<name> <request>`) as a REAL turn, so the skill is
  ACTIVATED in the chat context by `agent._apply_skill_slash` — never merely described. A
  reply answers only the prompt it replies to; any fresh message still reaches the agent.
  `/todo`
  (Telegram-only) lists every CURRENT task-graph node with its status and justification
  (`taskgraph.plan_nodes` + `threads.why_text` — the prompt formatter `render_todos`
  stays model-facing), so it never leaks into the shared catalogue. `/git [status|log [n]|
  repos|diff <path>]` (Telegram-only) is the Source Control panel as text: it calls the SAME
  handlers the inspector calls (`api_v02.git_repos/git_status/git_log/git_diff` → `repogit`),
  scoped to the bound session's workspace, so the phone shows the checkout the agent works in —
  branch/ahead/behind + change counts, the last commits with a relative age, the repositories
  list, or one file's diff (cuts at 24 rows and says so); read-only on purpose (stage/commit/
  push stay in the panel, one place takes write decisions). Every command that
  produces structure is sent as Telegram HTML (`<b>` headers, `<code>` ids/values,
  `<pre>` for tool I/O and `<blockquote expandable>` for a long justification, which the
  client collapses behind "show more"); a body with no markup stays plain text and an
  unparsable entity falls back to plain, so a message is never lost. A
  compaction is relayed to Telegram from the event itself: `compact_session` produces
  ONE numbered marker (`~140k → ~20k tokens …`) carried on `context.compact` and
  `context.auto_compact`, so a manual compaction from any surface AND an auto
  compaction mid-turn each appear in the chat once. Control:
  `GET /api/telegram/status` +
  `POST /api/telegram/{setup,pair,unpair,reconnect,logout}`, Settings ▸ Channels,
  `forge.py telegram …`; token in `.env` (`TELEGRAM_BOT_TOKEN`, a Settings ▸ Keys
  entry); knobs in `config/tools.yaml` → `telegram:`.
- **HTTP API** — see [CLI.md](CLI.md); optional bearer auth (`--token`). The server also
  listens over **HTTPS** on `--port + 1` (self-signed cert auto-generated in
  `<data home>/data/tls/`, `LONGRUN_TLS=0` to disable) so the page is a *secure context*
  and browser voice input works.

## Diagrams

`diagrams/` holds the rendered architecture. It is derived — never a second source
of truth — so a structural change updates this page first and the picture is
re-derived from it afterwards.

| File | Ships | What it is |
|---|---|---|
| `architecture.svg` | **yes** | the figure the README embeds; one self-theming file (light and dark from the reader's own preference) |
| `longrun-architecture.html` | no | the interactive build: five focus views (request path, test-time control, security and the marketplace's digest gate, state and evidence, orchestration), route probe, zoom |
| `longrun-architecture-detail.html` | no | the **exhaustive** map: one block per current subsystem (37 blocks) — dense by design, meant to be zoomed |
| `longrun-turn-workflow.html` | no | one agent turn end to end: assemble → model → parse → gate → tool → observe → keepgoing |

The folder holds **deliverables only**: the tracked README image, the high-level
`longrun-architecture.html` (five focus views, route probe, zoom), the exhaustive
`longrun-architecture-detail.html` (one block per subsystem — dense, so the
automated small-viewport legibility check flags it; open at ≥1920 px) and the
`longrun-turn-workflow.html`. The regeneration candidates are kept at
`.agent/docs/diagrams/<name>.candidate.json` (local working memory); archify's own
working folder `.archify/` is scratch and safe to delete. The image **and** the
three HTML views ship (`.gitignore` ignores `docs/diagrams/*` except
`architecture.svg` and `*.html`); the generator's JSON and its `.archify/` scratch
do not.
Both architecture pages are pinned to `4cfa5881` (2026-11-30); the high-level page
has 28 components and 46 labelled relationships, every block entered and leaving a
trace, the turn workflow 10 steps. The three blocks added since the previous
revision (`c08780b`) are the Telegram channel (a client that reaches the gateway
directly), Source Control (the workspace's git reader/writer) and the plan/spec
Documents (whose block is injected into the prompt); the turn workflow's flow is
unchanged — its only edit is the re-pinned revision and the drifted source lines.

Regenerate with `node <archify>/bin/archify.mjs finalize <type>
.agent/docs/diagrams/<name>.candidate.json docs/diagrams/<name>.html --repo-root .
--quality <profile> --json` (`standard` for the pages, `showcase` for the
workflow), passing the profile the candidate declares; then re-export the image
with `node <archify>/bin/export-svg.mjs docs/diagrams/longrun-architecture.html
docs/diagrams/architecture.svg auto` (the self-theming variant).

## Entry points

The repo-root `server.py`, `forge.py`, `mcp_server.py` are **launcher shims** (they put
`src/` on `sys.path` and call the package `main()`). Real code lives in
`src/longrun/<subpackage>/`; modules import each other with absolute
`from longrun.<subpackage> import ...` paths.

## Complete module inventory

Every module/script in the tree, grouped by macro-area — none omitted.
Generated from the tree; refresh it with the set (skill `architecture-docs`).

**`src/longrun/__pycache__/`** (0): .

**`src/longrun/agent/`** (14): `acceptance.py`, `agency.py`, `agent.py`, `agents.py`, `architect.py`, `automation_log.py`, `bridge.py`, `editorctx.py`, `prompts.py`, `role_seeds.py`, `session_jobs.py`, `subagent.py`, `swarm.py`, `trace_policy.py`.

**`src/longrun/core/`** (43): `api_v02.py`, `artifacts.py`, `capabilities.py`, `chat_starts.py`, `commands.py`, `configfiles.py`, `connectors.py`, `context_breakdown.py`, `deck_views.py`, `diagnostics.py`, `events.py`, `evolution.py`, `forge.py`, `git_analysis.py`, `harness_attach.py`, `health.py`, `homemove.py`, `httpapi.py`, `inflight.py`, `market.py`, `market_plugins.py`, `market_sync.py`, `market_taxonomy.py`, `matrix.py`, `repogit.py`, `restart.py`, `scheduler.py`, `self_repair.py`, `server.py`, `settings.py`, `shutdown.py`, `sidebar_order.py`, `slash.py`, `sse.py`, `telegram/binding.py`, `telegram/channel.py`, `telegram/client.py`, `telegram/render.py`, `telegram/slash.py`, `trace_export.py`, `turnstate.py`, `webhooks.py`, `webui_guard.py`.

**`src/longrun/evolve/`** (1): `optimizer.py`.

**`src/longrun/gen/`** (2): `generate.py`, `surfaces.py`.

**`src/longrun/harness/`** (207): `backtrace.py`, `capability_protocol.py`, `checks/admission_schedule.py`, `checks/anytime_cert.py`, `checks/api_contract.py`, `checks/approval_audit.py`, `checks/arch_staleness.py`, `checks/assumption_carry.py`, `checks/attestation_trust.py`, `checks/autodebug_register.py`, `checks/autonomy.py`, `checks/awareness.py`, `checks/belief_probe.py`, `checks/budget_audit.py`, `checks/capacity_pools.py`, `checks/compensation.py`, `checks/completion_gate.py`, `checks/complexity_frontier.py`, `checks/composed_harm.py`, `checks/conduct_audit.py`, `checks/context_cost.py`, `checks/context_folding.py`, `checks/context_pipeline.py`, `checks/context_prefetch.py`, `checks/context_regime.py`, `checks/context_tariff.py`, `checks/continuation_audit.py`, `checks/continuation_policy.py`, `checks/criterion_verification.py`, `checks/cross_env_tasks.py`, `checks/defense_envelope.py`, `checks/deliberation_audit.py`, `checks/detour.py`, `checks/diagnostics.py`, `checks/dialogue_allocation.py`, `checks/doc_maintenance.py`, `checks/dreaming.py`, `checks/evals_baseline.py`, `checks/evidence_gate.py`, `checks/evidence_replay.py`, `checks/evidence_review.py`, `checks/evidence_scope.py`, `checks/evidence_warrant.py`, `checks/evolution_capabilities.py`, `checks/execution_fingerprint.py`, `checks/execution_policy.py`, `checks/exfil_defense.py`, `checks/expectations.py`, `checks/experiment_ledger.py`, `checks/fast_path.py`, `checks/fault_episode.py`, `checks/flow_guard.py`, `checks/gain_control.py`, `checks/gap_leak.py`, `checks/gateway_shape.py`, `checks/governance.py`, `checks/graph_topology.py`, `checks/guideline_budget.py`, `checks/handoff_audit.py`, `checks/handoff_depth.py`, `checks/handoff_governance.py`, `checks/harness_coverage.py`, `checks/harness_evolution.py`, `checks/harness_record.py`, `checks/harness_update_gate.py`, `checks/history_truth.py`, `checks/hypergraph_ke.py`, `checks/instruction_audit.py`, `checks/intake_gate.py`, `checks/intent_contract.py`, `checks/intent_journal.py`, `checks/invocation_reliability.py`, `checks/lesson_gate.py`, `checks/local_cost.py`, `checks/longhorizon_eval.py`, `checks/measurement_spec.py`, `checks/memory_commune.py`, `checks/memory_credit.py`, `checks/memory_poison.py`, `checks/model_budget.py`, `checks/model_handoff.py`, `checks/multiagent_formation.py`, `checks/must_say.py`, `checks/number_provenance.py`, `checks/operational_policy.py`, `checks/optimizer_memory.py`, `checks/orchestration_credit.py`, `checks/outcome.py`, `checks/paired_trial.py`, `checks/patch_probe.py`, `checks/pipeline_traceability.py`, `checks/platform_eval.py`, `checks/preset_audit.py`, `checks/preship_gate.py`, `checks/principal_policy.py`, `checks/principals.py`, `checks/priority_criteria.py`, `checks/privacy_audit.py`, `checks/privacy_memory.py`, `checks/program_judge.py`, `checks/progress_guard.py`, `checks/prompt_audit.py`, `checks/provider_binding.py`, `checks/purple_loop.py`, `checks/redteam_coverage.py`, `checks/reference_integrity.py`, `checks/regret_ledger.py`, `checks/render_defense.py`, `checks/repair_audit.py`, `checks/replay_parity.py`, `checks/requirement_loop.py`, `checks/resolution_budget.py`, `checks/restart_verify.py`, `checks/reversibility.py`, `checks/round_controller.py`, `checks/rubric_verification.py`, `checks/rule_port.py`, `checks/rule_retrieval.py`, `checks/scoring_mode.py`, `checks/secure_replan.py`, `checks/security_lattice.py`, `checks/selective_replay.py`, `checks/self_directed.py`, `checks/session_protocol.py`, `checks/setup_blocks.py`, `checks/silent_edit.py`, `checks/simulator_audit.py`, `checks/skill_adapter.py`, `checks/skill_cache.py`, `checks/skill_cfi.py`, `checks/skill_compiler.py`, `checks/skill_conflict.py`, `checks/skill_evolution.py`, `checks/skill_flow.py`, `checks/skill_gate.py`, `checks/skill_grounding.py`, `checks/skill_prune.py`, `checks/skill_quality.py`, `checks/skill_repair.py`, `checks/skill_retrieval.py`, `checks/skill_value.py`, `checks/sparse_eval.py`, `checks/state_evidence.py`, `checks/stateful_scheduling.py`, `checks/step_zero.py`, `checks/stress_evolution.py`, `checks/takeover_eval.py`, `checks/team_safety.py`, `checks/teammate_eval.py`, `checks/tool_extension.py`, `checks/tool_graph.py`, `checks/transcript_privacy.py`, `checks/trap_path.py`, `checks/trust_boundary.py`, `checks/uncertainty_context.py`, `checks/validation_ladder.py`, `checks/value_disposition.py`, `checks/work_transfer.py`, `checks/write_integrity.py`, `compaction_brief.py`, `compaction_cache.py`, `completion_signal.py`, `conversation_health.py`, `counterfactual.py`, `cycle.py`, `docs_guard.py`, `domain_adapter.py`, `edit_loop.py`, `effect_recovery.py`, `effect_state.py`, `effect_types.py`, `env_card.py`, `execution/compose.py`, `execution/contrast.py`, `execution/editors.py`, `execution/gateway.py`, `execution/probe.py`, `execution/runner.py`, `execution/snapshot.py`, `execution/unixshim.py`, `execution/whole.py`, `graph_topology.py`, `harness_audit.py`, `harness_coverage.py`, `hazard_notice.py`, `intent_audit.py`, `invariants.py`, `library.py`, `manifest.py`, `memory_authority.py`, `memory_channel.py`, `model_cascade.py`, `modelcf.py`, `observation.py`, `prefix_score.py`, `recall_log.py`, `record.py`, `regularizer.py`, `reuse.py`, `run_metrics.py`, `shellread.py`, `skill_os_contract.py`, `skills_maintenance.py`, `time_budget.py`, `tool_policy.py`, `verification_transport.py`, `work_report.py`, `workspace_check.py`.

**`src/longrun/integrations/`** (2): `paperclip_adapter.py`, `paperclip_bot.py`.

**`src/longrun/interop/`** (7): `acp.py`, `agent_plugins.py`, `browser_gate.py`, `mcp.py`, `mcp_client.py`, `mcp_codemode.py`, `mcp_server.py`.

**`src/longrun/memory/`** (28): `anchors.py`, `attribution.py`, `autoidx.py`, `checkpoints.py`, `chunk.py`, `codeindex.py`, `conflict_surface.py`, `costlog.py`, `docio.py`, `dreaming_runner.py`, `embedcfg.py`, `fact_ledger.py`, `indexcfg.py`, `knowledge.py`, `lifecycle.py`, `matrix_promoted_hooks.py`, `memory.py`, `operator_memory.py`, `read_boundary.py`, `rewind.py`, `rule_surface.py`, `rules.py`, `semantic.py`, `skills.py`, `sqlkit.py`, `stores.py`, `threads.py`, `vectors.py`.

**`src/longrun/model/`** (20): `answer_cache.py`, `compaction_config.py`, `context_engine.py`, `context_limits.py`, `costs.py`, `decision.py`, `embed.py`, `genai_semconv.py`, `keys.py`, `otel_tracing.py`, `prompt.py`, `providers.py`, `rerank.py`, `rllm.py`, `routing.py`, `runmetrics.py`, `structured.py`, `tool_clearing.py`, `vault.py`, `vision.py`.

**`src/longrun/orbit/`** (6): `api.py`, `attention.py`, `bay.py`, `decisions.py`, `orchestrator.py`, `registry.py`.

**`src/longrun/orchestrate/`** (8): `handoff_policy.py`, `jobcost.py`, `jobs.py`, `orchestration.py`, `roles.py`, `routines.py`, `scan.py`, `teams.py`.

**`src/longrun/plan/`** (16): `artifacts.py`, `bestofn.py`, `canary.py`, `commitment.py`, `difficulty.py`, `docs.py`, `goal.py`, `heldout.py`, `judge.py`, `keepgoing.py`, `prm.py`, `procedure.py`, `stopping.py`, `taskgraph.py`, `turn_verify.py`, `verify.py`.

**`src/longrun/research/`** (3): `executor.py`, `research.py`, `researchcfg.py`.

**`src/longrun/tools/`** (33): `approval_review.py`, `approvals.py`, `bgjobs.py`, `curation.py`, `devices.py`, `diag.py`, `edits.py`, `hooks.py`, `matrix_guard.py`, `permission_mode.py`, `promoted/_patterns.py`, `promoted/agentcall.py`, `promoted/artifacts.py`, `promoted/chatroom.py`, `promoted/commands.py`, `promoted/connectors.py`, `promoted/cost.py`, `promoted/diskrot.py`, `promoted/graph.py`, `promoted/grep.py`, `promoted/market.py`, `promoted/ruleaudit.py`, `promoted/skilltemp.py`, `promoted/sysprobe.py`, `promoted/test.py`, `promoted/toolcontract.py`, `promoted/webhooks.py`, `promoted/webui.py`, `registry.py`, `sandbox.py`, `sandbox_escape.py`, `term.py`, `tools.py`.

**`src/longrun/util/`** (22): `dag.py`, `dataio.py`, `delivery.py`, `evals.py`, `fswrite.py`, `improve.py`, `inbox.py`, `meta.py`, `osutil.py`, `paths.py`, `provenance.py`, `residency.py`, `runtree.py`, `selection.py`, `skills_miner.py`, `steering.py`, `stt_worker.py`, `textkit.py`, `tracing.py`, `tts_voices.py`, `tts_worker.py`, `voice.py`.

**Repo root launchers** (3): `forge.py`, `mcp_server.py`, `server.py`.

**`scripts/`** (21): `scripts/arch_staleness.py`, `scripts/bench-gaia.sh`, `scripts/bench-jobbench.sh`, `scripts/bench-lhb.sh`, `scripts/bench-polyglot.sh`, `scripts/bench-swebench.sh`, `scripts/bench-terminal-bench.sh`, `scripts/check.sh`, `scripts/count_god_units.py`, `scripts/count_import_cycles.py`, `scripts/count_private_attrs.py`, `scripts/count_private_imports.py`, `scripts/count_silent_excepts.py`, `scripts/gaia_postmortem.py`, `scripts/guardrail-baseline.txt`, `scripts/hooks/guard_git.py`, `scripts/new_test.py`, `scripts/open-ui-voice.bat`, `scripts/open-ui-voice.ps1`, `scripts/preship_gate.py`, `scripts/seed_teams.py`, `scripts/tb-screen.sh`.
