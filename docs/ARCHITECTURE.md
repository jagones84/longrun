<!-- arch-stamp: commit=99f728b3c958ed5494380cd2ea2c575832bf6ce8 date=2027-01-02 -->
# Longrun Architecture



*Living map. The code is the source of truth; this is the map. Update it in the
same commit as any structural change (freshness rule, 2026-10-25). This file is
ALSO the technical specification: no separate `TECHNICAL*`/`SPEC*` document
exists, so spec and architecture are stamped and refreshed together by the one
mechanism — skill `architecture-docs`, drift measured by
`scripts/arch_staleness.py` (threshold in `config/docs.yaml`). Update/restart
procedure: [`docs/UPDATING.md`](UPDATING.md).* The component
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
- Scope and non-goals
- Safety model
- Interfaces
- Diagrams
- Doc review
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
     A delegated worker MAY spawn subagents (`agentcall`) to carry out its own part
     (operator order, 2027-01-01) — the prompt prohibition was removed; the
     coordinator's PLAN turn stays read-only and must not do the team's work itself.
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
   interruption, never two. A **parked** subjob is the exception (2027-01-01): it
   stays `parked`, its checkpoint is KEPT for `inflight.recover()` to continue the
   same turn, no redelivery is made, and a watcher (`_one_parked`) reads the durable
   state and concludes the subjob ONCE when the resumed turn ends.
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
   line. **Team-top (one predicate, `AgentRegistry.is_team_top`, J53):** an agent
   with ≥1 direct report and no manager sharing one of its teams — a manager who
   is the Architect (A1) or sits outside its teams does not disqualify, so the boss
   of T6 (reports to A1) is team-top; an intermediate boss with a same-team manager
   above is not. Derived from the live org graph at check time (no stored flag):
   gaining a first report sets it, an overlay boss in the same team resets it,
   removing the overlay or the last report/membership recomputes it. An explicit
   `allow_architect` bool still wins over the predicate in `access_from_record`
   and in the `sessions` gate (`tools.py`), which share this one definition.
   `graph` (author + `job.create`/`dispatch`) and `subagent.spawn` materialise
   agents into this same address space — no separate stop/steer engine exists.
   Every delegation verb reports the same delivery contract (mode + session/job
   handle + how to monitor: `job.get` / `sessions.read`, wait via `job.wait` /
   `sessions.wait` / `wait:true`) — `graph.dispatch` runs on the same jobs engine
   as `dispatch`, `sessions.send`/`goal`/`job.wait` on the same inbox rule.
   **One delivery per subjob unit, on EVERY door (2027-01-01).** `sessions.send` and
   `agentcall.steer` accept `job` + `subjob` (+ `attempt`) and consult the ONE durable
   receipt owned by `orchestrate.receipts` (`claim_delivery` / `claim_delivery_once`,
   `job_dispatch.json`) BEFORE anything is delivered: a redelivery of a subjob already
   OPEN is a no-op with a `job.subjob.duplicate` receipt and NEVER preempts the turn
   working on it, and the refused sender gets the ORIGINAL `message_id` back to WAIT on
   instead of re-sending (the unit rides the durable wait record, so the handle survives
   a restart). The receipt is honoured by ANY live owner, not only the claiming process,
   so two live lanes can never run one unit. `delegate.status` reads the child from
   DURABLE sources (`subjob_units` from `orchestrate.receipts` reading the job store, the
   worker's turn checkpoint, the wait registry) and answers `state` / `state_since` /
   `state_on` / `units` — working, waiting (on what), parked, done, failed — identically
   before and after a restart.
   **ONE entity, ONE truth — the state-machine invariant (2027-01-01, operator
   order).** Every entity that lives across several components has ONE durable state
   machine in ONE home; every transition is recorded there and every component READS
   that state — nobody re-derives it from private timers or local copies. A
   suspension (park, wait, pause) is a STATE of the entity, never a closure: the
   entity's life is measured on its own terms, not on those of one of its parts (a
   turn ending ≠ the work finished). No blind retry: whoever cannot see a conclusion
   waits on the entity's durable state. For a subjob the home is
   `orchestrate.receipts` over the durable job row: `delivered → working ⇄
   parked/waiting → done|failed` (terminal), written ONLY through
   `subjob_transition`/`apply_transition` (append-only `transitions` history on the
   row); `subjob_is_open` covers every non-terminal state, the delivery receipt
   lives as long as the SUBJOB (a durable receipt is honoured even after its owner
   pid dies, so a restart never re-delivers an open unit), the dispatch doors, the
   job engine, the boot reconcile, the send wait (`wait_on` resolves the subjob's
   durable state) and `delegate.status` all read this ONE machine. The messenger is
   never the defect: REMAINS keeps reopening the real problems it finds (its reopen
   mechanism is untouched); a loop that spins is fixed by fixing the GENERATORS of
   its voices — a killed process with a durable checkpoint to resume from, a
   resumed turn that re-scanned someone else's failures (`inflight.py` now passes
   the turn's real `since`), a subjob failure no state machine owned to the end.
   The full class audit lives in `docs/ONE-ENTITY-ONE-STATE-AUDIT-2027-01-01.md`.
   **The completion notice is delivered ONCE (2027-01-01).** `sessions.send`'s
   `_watch_send` persists `handoff_delivered` in the durable wait registry BEFORE
   delivering, boot `delivery.resume()` skips an already-notified record, and a
   wait whose Orbit job was lost to a restart resolves the peer's DURABLE state
   (turn checkpoint + transcript; a parked turn is a suspension, not a completion).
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

**A PARK is a SUSPENSION, not a closure** (2027-01-01). A turn parked on `sessions.wait`
(or a drain) records `chat.parked`; its own `run.end`/`chat.stream.end`/`chat.done` bracket
is never read as the turn ending, and it is never stale-dropped at boot — the per-turn
verdict in `util/delivery.py` (`_PARK_BRACKET_KINDS`, `_PARK_KIND`, `_row_turn`) is
park-aware and a parked turn is continued through the existing resume path. `chat.done`
joined the bracket on 2027-01-01: the sync worker's `turn_end` publishes it for a parked
turn, and a live 20-step turn parked at step 5 shipped `chat.parked` → `chat.done` →
`run.end(done)` so boot discarded it as already closed — a `chat.done` with no re-opening
`chat.run` after the park is the suspension's frame, and the continuation's own re-park
(`meta.parked_by_shutdown`) suppresses it on the resume path too (pin `11b9c794a627`). 
A resume DELIVERY does not consume the interruption: the mark in `inflight_resumed.json`
is generation-tracked (`_resumed_entry`/`_mark_resumed` carry ts, count and the turn
counters seen at delivery), so a continuation killed before its first persisted step reads
as a NEW interruption at the next boot and is resumed again — never skipped as "already
resumed" while its journal turn is still open; Mid-round tool completions count as resume progress (`tools_completed`,
pending-gated and guarded against missing/corrupt counters), so a resumed turn
that is working through tools is never falsely exhausted as zero-progress
(pin `1e5c3aab` lineage, hardened `8e209eb5`). Past `restart_resume_zero_progress_max`
(default 3) zero-progress deliveries the turn is closed LOUDLY (`_resume_exhausted`: honest
banner, `inflight.resume_exhausted` event, autodebug entry, checkpoint dropped) instead of
retried or skipped in silence (pin `b858bc06742c`). The `sessions.wait` registry is durable
(`_sends_write`/`_sends_load`/`resume()`): after a restart the boot re-arms every live
wait, so a resumed turn's wait resolves its peer's durable message. Locked by pin `8781b8b3589f`.
A repeated `recover()` for the SAME attempt is idempotent (2027-01-02): the mark also
records the re-stamped checkpoint `ts` it wrote, and only an open/parked journal verdict
lets the zero-progress retry fire (pins `cc40c404a6c7`, `eb46bf19847d`); `turnstate._write`
keeps `ts` monotonic (`prev + 1 ms`) so a re-stamp inside one millisecond still yields a
fresh interruption identity (pin `b858bc06742c`).

**The chat shows a live activity line for the running turn** (2027-01-01). `#actBar` — a
slim strip in the `#compactBar` family above the composer — reports the current phase
(`tool` / `wait` / `model` / `reply` / `work` / `parked`) plus elapsed, anchored to server
timestamps and fed by the turn stream (`chat.run`, `chat.phase`, `tool.call`,
`tool.progress`, `tool.output`, `tool.result`, `chat.delta`, `chat.parked`,
`chat.final`/`chat.error`). After `ACT_STUCK_SECS` (90 s — three missed 30 s heartbeats) it
degrades to an absence report ("no progress for Xm — last activity: …"), never a death
verdict. Seeded from `/api/tools/running` on session open, switch, reconcile and re-attach
(`webui/assets/app/15-feed.js` `_actSet`/`_actProgress`/`_actIdle`/`_actSeed`).

**The `harness → LLM` chat label is the wire** (2026-11-05). One chip exists per
message actually appended to the outgoing list, its body is that message verbatim
(role + `[harness] ` prefix), and a suppressed repeat is only a counter on the
message it repeats. Nothing the model never received is shown under that label, a
message withdrawn by the mid-turn trim takes its chip with it (`harness.drop` +
`stores.drop_inject`), and `sess["injects"]` records exactly the sends (no merge),
so live, reload and wire agree.

**Every injected user turn names its sender, and the WebUI label fails closed** (2027-01-01).
Operator order: *"i cant accept messages sent by external or other agents with no
identifications (they appear sent as YOU) but its not me"*. A `user`-role row is now
attributable from TWO places, both derived once in `util/provenance.py`: the CONTENT
(the model reads who wrote it) and the META (the WebUI labels the bubble).
`stamp_sender()` prefixes a non-operator text with `[from <name>] `, or
`[harness] from <name>: ` when the harness authored it — the harness mark stays FIRST
so the SPA renders a notice and never a `YOU` bubble; the operator's own door writes
the token `OPERATOR_SRC` (`"operator"`) into the meta and leaves the text UNTAGGED,
because his words ARE his intent. `sender_meta()` records the bare session id in
`sender`/`sender_session` plus `subjob` through the ONE codec
(`harness.recall_log.sender_fields`). Stamping is one-shot: a text that already carries
an envelope — or the peer mail `[message from session …]` / the handoff
`[handoff from …]` a delivery applied — is never stamped twice, and `sender_from_text`
reads a name back ONLY out of a `[harness] from …` head, so a plain message that
happens to start with `[from …]` cannot name its own author: provenance is a property
of the DOOR, never of the payload. The doors that stamp: the `httpapi` chat and
headless doors (`/api/chat`, `/api/sessions/<sid>/chat`, an undeclared interactive call
being the operator's), `api_v02` run/goal/steer, `agent.harness_wrap` and
`_steer_sender` for a harness-injected turn and a foreign steer,
`util.inbox._wake_parts`/`wake_sender` for a wake turn, and `plan/remains_loop.py` +
`core/inflight.py` for the REMAINS re-open and the restart continuation. On the WebUI
side `who()` (`webui/assets/app/03-pwa.js`) has THREE states and fails CLOSED:
`sender === "operator"` with no subjob renders `YOU`; a recorded foreign sender renders
`<sender> · <subjob>`; nothing recorded renders `unattributed` — never `YOU`. Pins
`8ddbf4f6d0e6` (an unattributed turn is never YOU, and the operator's own doors prove
themselves) and `b8bc4434fe6c` (every non-operator injection names itself in content
AND meta).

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
turn cannot resurrect them with a later save) — and the meter state with them, through
`forget_meter_state` (2027-01-01: emptying the transcript there was not enough, because
the snapshot's `ctx` and real-token register still wrote 111840 tokens back over the
session that had been cleared, pin `92f443cda620`); a snapshot loaded AFTER the clear
appends normally, both bookkeeping keys are stripped before `write_json`, and
`session.cleared` stays the one event the WebUI reacts to. The clear still
serialises with a FOREIGN session's turn (`_turn_lock`), but the session's OWN
turn passes `from_turn=True` and takes no lock: that turn is blocked waiting for
this very call, so a `batch` item on a pool worker deadlocked the session
(measured 2026-11-15 18:38: the turn froze after `approval.auto`), while the
tombstone and the save lock keep the write safe. `86a5c67b3845` pins the whole order
(9/9), `3323a2e5a10b` the lock rule (9/9); `66fe636d3976` (reset), `09ca5f8f0c75` (merge) and `4d496cc30e26`
(deliberate truncate) stay green.

**A display cutoff hides the thread without touching the context** (2027-01-01).
`ui_from` is a DISPLAY cutoff, not a transcript edit: `POST /api/thread_hide` (the
WebUI control behind the `/thread hide` slash command, `/thread show` to undo)
persists `ui_from=len(messages)` and records it as a live-operator field
(`stores.live_fields_changed`), so a running turn's own save re-applies the
operator's choice instead of reverting it. `_history_window` in `core/httpapi.py`
renders from the cutoff on (clamped, corrupt-safe, `has_more` keeps its visible
meaning) while `messages` — everything the model sees — is untouched, and
`memory/threads.outline` drops ledger groups that end before or straddle the
cutoff so the chapters rail describes the same visible thread (pins
`7c1d0e5a9b34`, `3f6a2b8c1d47`).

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

**An explicit model never silently falls back, and an error names the model that refused**
(2027-01-01). `server.stream_with_fallback(explicit=True)` — passed when the resolved model
is the operator's intent (a composer pick or a session pin) — makes the chain the SELECTED
model alone, so a refusal from one provider is never papered over by walking the role chain;
role-default turns keep the chain. The loop classifies/publishes `model.error` against the
raised error's `failed_model` annotation with `requested_model` preserved, so the ledger
names the model that actually refused instead of the one configured. `rllm.completion_body`
dedupes `tools` by function name (keep-first) at the ONE body builder every provider call
passes through, and the turn's native-schema offer never appends a wire name already in the
list — the wire list never carries two functions with the same name.
(`core/server.py` `stream_with_fallback`, `model/rllm.py` `completion_body`.)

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

**The cost ledger keeps a CUMULATIVE rollup beside its rolling window** (2027-01-01). A
session ledger stores `entries` (the ROLLING window, bounded by `MAX_CALLS` and
`cost_retention_days`) AND `rollup` — all-time counters folded on EVERY append BEFORE the
slice — so an all-time total no longer stops at the 2000-call cap; `rollup_basis` says
whether the headline came from `stored`, `derived` or `window` (`model/costs.py`, pin
`79d737217d17`). A corrupt or partial rollup is not trusted blindly: every counter must be
present, corrupt inner fields are rejected, and a rollup rebuilt from retained rows is
marked as recovered, so a damaged file can neither crash nor poison a total. The cost view
lives in the **`cost` namespace**: `cost.status` (one session or the total, `timeframe`,
`tail`, `approval: auto`) and `cost.reset` (one session or `total`, destructive,
`approval: required`); a bare `cost` resolves to `cost.status` — never the alphabetically
first `cost.reset` — and `reset` + `timeframe` is refused (exit 64).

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
| `memory/` | `memory.py`, `anchors.py`, `skills.py`, `rules.py`, `checkpoints.py`, `stores.py`, `trash.py`, `knowledge.py`, `codeindex.py`, `vectors.py`, `embedcfg.py`, `indexcfg.py`, `chunk.py`, `costlog.py`, `docio.py`, `autoidx.py`, `rewind.py`, `threads.py`, `sqlkit.py`, `rule_surface.py`, `read_boundary.py`, `conflict_surface.py`, `fact_ledger.py` (rounds 110–119: render order, epoch-validated reads, preserved disagreement, versioned facts) |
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

* `harness/checks/` — the 178 report-only checkers: the per-paper groups plus the
  first-party readers of Longrun's own stores (`autodebug_register`, the register's
  open queue, its repeats and its unguarded fixes — `forge.py autodebug`). Pure data
  in, verdict out; only `core/forge.py` imports them. Two Round-197 gates live here
  and are exposed as `forge` subcommands: `memory_promotion` (`forge memory-promotion
  validate|promote|advise`) treats a memory write as a PROMOTION — a durable fact
  carries its memory class, purpose, source units, originating principal, corroboration,
  scope, validity window, `supersedes` chain and retraction owner, a proposal
  corroborated only by its own proposer is refused, the two AUTHORITY classes
  (`authorization`, `policy`) cannot be written by an untrusted proposer, and a
  chat-scoped remark never becomes a durable fact; and `prefix_stability` (`forge
  prefix-stability divergence|track|advise`) asserts the stable prompt prefix is a
  CONTRACT — consecutive turns tagged `stable`/`volatile` return `stable`,
  `appended` (prefix only grew, cache stays warm) or `moved` (a byte INSIDE the stable
  half changed — a cache bust, named down to the segment). Both are pure: dicts in,
  verdict out. A third Round-198 gate lives here too: `tool_definition_drift`
  (`forge tool-definition-drift audit|advise`) fingerprints each external MCP tool
  definition (full canonical JSON) at first sight, so a later inventory whose
  description/schema/annotations changed — a rug pull / tool poisoning (OWASP
  MCP03:2025) — is flagged by field class instead of being trusted forever because
  it was approved once; poisoning signals in the texts are scanned recursively
  (pin `b41777232220`).
* `harness/execution/` — the 11 gated executors (`probe`, `runner`, `editors`,
  `compose`, `contrast`, `whole`, `snapshot`, `gateway`, `unixshim`,
  `visual_verify`, `external`). The ten experiment executors are reached only by `cycle` (with
  `dry_run=False`), and only after `whole.readiness()` passes; `external` is
  the external-harness delegate — a session whose MODEL is a `kind: harness`
  provider runs its chat turn on that installed binary, and Longrun keeps the
  harness's own session id per session to resume it; tests inject a fake runner.
* `harness/` root — the 46 modules the running app imports (live turn seams,
  read-only HTTP surfaces and their support, including `harness_evolution`
  (moved up from `checks/` on 2026-12-27: `util/improve.py` and
  `harness/checks/autodebug_register.py` reach its verdicts at runtime),
  `governance` and
  `answer_grounding` (moved up from `checks/` on 2026-12-21: the after-stage
  guardrail and the `route_step` policy gate reach them at runtime, and the
  report-only zone keeps re-export shims under the old names), `hazard_notice`,
  `work_report`, `effect_state`, `compaction_brief`, `model_cascade`,
  `completion_signal`, `prefix_score` (the E-1 prefix score, `e3ba9d63482f`),
  `env_card`, `edit_loop`, `time_budget`,
  `harness_coverage` (round 171 — the ETCSLV self-rating),
  `run_metrics` (the per-run cost/latency census, `8ac70acea94c`),
  `docs_guard` (the tracked docs' links/anchors, read by the `harness` tool's
  `docsguard` action and by `forge.py docsguard`) and
  `graph_topology` — the ONE topology census read by `orbit/api` and
  `forge.py graph` (round 169), whose audit lives in `checks/` — below), and
  `visual_gate` (moved up from `checks/` on 2027-01-01 — commit `1fcc6a8c`,
  merged `df8b9644`: `evolve.commit` and the
  source-control commit door reach `verdict()` at runtime, so the visual-artifact
  rule is a live seam, not a report-only checker; `harness/execution/visual_verify.py`
  records the look and `config/docs.yaml` `doc_review.generated` exempts derived files).
  `verdict()` accepts the UNION of viewer-named evidence rows inside the TTL, so four
  artifacts each looked at separately are covered, while a row with NO viewer is still
  refused — that row is a record that nobody watched the render (pin `5ef1d8c394d2`);
  its refusal names the fix: pin `roles.vision` in `config/routing.yaml` (the vision
  role added 2027-01-01 alongside the union verdict) and re-run `visual_verify`.
  `model/vision.caption_ex` (2027-01-02) returns the REAL caption-failure reason
  alongside the surrogate text (guarded JSON parse, no path/URL leakage in the
  reason), so `visual_verify` and the blind-session attachment notice name the
  provider's actual refusal instead of blaming an empty config (pin
  `7c3f9a1d2be4`).
* `agent/agent.py` batch lane — every `batch` item is validated BEFORE any of them runs
  (2027-01-01): a top-level harness action inside `calls` refuses the WHOLE batch, naming
  the item index and the correct shape, instead of being dropped silently while its tool
  siblings ran.
* `model/rllm.py` offline predicate — `LONGRUN_OFFLINE=1` forbids a SOCKET, not a question
  asked of a test double: `_offline()` is `_env_offline() and _STUB_DEPTH == 0`, and a pin
  that replaces the opener declares it explicitly with `stubbed_network()` (never inferred
  from the opener's identity, which a logging wrapper could defeat) (2027-01-01).
  `router_stream` obeys the same killswitch: under `LONGRUN_OFFLINE=1` it refuses a model
  call unless a `stubbed_network()` double is declared (pin `1d8f2646727d`).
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
`skills/core/autodebug/SKILL.md`, injected always-on into every system prompt by
`memory/skills.mandatory_bodies()` (the head above the skill's `<!-- always-end -->`
marker; the rest of the same file loads on demand via `skills.read`). A fix closes an entry with `status: fixed` + the evidence
and a rename to `--FIXED-<YYYYMMDD>` (a non-problem: `--OBSOLETE-<YYYYMMDD>`), and the rename
REQUIRES a guard — `pin:` (a regression pin that goes red without the fix) or `pin_exempt:`
with a concrete reason.

The closer is a DEDICATED recurring session: agent `Janitor (autofix)` (A8) driven by routine
`autodebug-janitor` (daily 04:00), whose brief is the skill's Triage section — read the
register, fix EVERY open entry it can ONE at a time through `evolve` (no per-round cap —
operator 2026-12-30), close each
with the protocol, report once, stay silent when nothing is open.

Since 2026-12-17 the janitor is a PINNED resident session, like the Architect: undeletable,
and reaching the exclusive (`namespace.tool`) tools through the SAME `SYSTEM_SESSIONS` set
(no second gate). The four residents live in ONE table, `architect.RESIDENTS`
(id, title, stateless, undeletable): `SYSTEM_SESSIONS` (who is systemic) and
`UNDELETABLE_SESSIONS` (who the delete guard refuses) both derive from it, and
`ensure_resident_sessions()` repairs them all at boot. The janitor is NOT stateless — its
transcript IS the round log — and its `A8` is pinned in `agents.PINNED_AGENT_IDS` so the
routine's `agent: A8` binding survives a registry reset. Since 2026-12-31 a fourth
resident, the Doc Keeper (`doc-keeper`, undeletable, not stateless — its transcript is
the round log), joins them; every resident must carry a seed body in
`role_seeds.RESIDENTS` (`missing_seed_sessions()` / `orphan_seed_sessions()` in
`src/longrun/agent/role_seeds.py`), and a gap surfaces as the
`residents.role_seed_missing` / `residents.role_seed_orphan` diagnostics instead of a
silent prompt-less boot (pin `2fdbab37c1cb`).

The register was WRITE-ONLY until 2026-12-17: nothing under `src/` read it, and registration
dedup scanned OPEN files only, so a defect that came back after its `--FIXED` rename looked
exactly like a brand-new one — the same class could be "fixed" every night unnoticed.
`harness/checks/autodebug_register.py` (read-only, `forge.py autodebug`) is that read: the
OPEN queue already ordered by severity × occurrences, the REPEATS (a declared `repeat_of:`, or
a class-key overlap named `suspected` — a pointer, never a claim), the `--FIXED` entries that
carry no guard, the per-day rounds (opened / closed / repeats) and a trend verdict that stays
`not-enough-data` below three days of activity, so "better each round" is a number instead of
an assertion. Since 2026-12-25 the SAME read is the round's own GATE: `forge.py autodebug
--strict` exits `1` while a `--FIXED` entry carries no `pin:`/`pin_exempt:` — the read that
NAMED the unguarded fixes now FAILS the round on them (2026-12-25: 3 historical `--FIXED`
entries had their pins only in prose, so the gate was green-by-default; the `pin:` field is
now mandatory and those entries were conformed).

Since 2026-12-26 (J55.1, pin `7d665744bc05`) repeat crossings register MECHANICALLY, not by
prompt duty: the failed lane writes via `_register_failed_repeat_autodebug`, a forgiven
SUCCESSFUL repeat writes via `_register_repeat_autodebug` from `_repeat_record` (every lane —
single/readpath/batch/batch-path — funnels through it), and a fired read-loop note writes via
`_register_read_loop_autodebug` at its caller. All three share `_register_autodebug_crossing`:
one OPEN entry per slug (`failed-repeat-`/`successful-repeat-`/`read-loop-<md5[:8]>`), deduped
by slug scan, occurrences carrying the in-turn count, fail-open (a register write never breaks
a turn). Prompt-only filing was violated 2026-12-26 (entry filed late, only after the operator
asked); the crossing itself now writes the entry, and the 2026-12-26 never-kill contract is
unchanged.

Since 2026-12-31 the SAME read carries five more axes the janitor's round acts on (all derived
in `autodebug_register.py`, no second reader). CLASSIFY: every entry carries a structured
`failure_mode:` from a FIXED enum (MAST-inspired) — the harness stamps a deterministic
best-effort value at filing time (`failure_mode_source: deterministic`, the caller passes the
mode it KNOWS: `failed-repeat`→`tool_error`, the repeat/read-loop lanes→`step_repetition`,
`unreported`→`incomplete_verification`; a legacy entry falls back to a text classifier), the
janitor may refine it, and an out-of-enum value is a finding — filing coerces an out-of-enum `failure_mode` to `other` fail-closed (`agent.py` `_register_autodebug_crossing` validates against `checks/autodebug_register.FAILURE_MODES`, with the same list inlined as fallback; the strict checker finding prints the members) (2027-01-01); the read COUNTS them
(`failure_mode_distribution`, dominant modes first — triage follows the dominant class). EVIDENCE-
GATED CLOSURE: `--strict` also exits `1` when a `--FIXED` entry pins a test id that resolves to
NO file on disk, or records a `prediction_outcome:` that is not `verified`. DETERMINISM
GRADUATION: entries are CLUSTERED by (`failure_mode` + normalised class slug); a cluster at/over
`runtime.autodebug_graduation_threshold` is flagged `graduation: required` (the class needs a
deterministic guard, not another LLM instance). CORPUS RE-VERIFICATION: `forge.py autodebug
--reverify [--run]` re-runs the pins of the `--FIXED` entries through the isolated battery
runner and REOPENS IN PLACE (`status: open`, occurrences bumped, `reopened_at:`/`reopen_reason:`
— never a rename, the data home is never moved) each entry whose pin FAILED; it is the janitor
round's closing step, before `--strict`, gated by `runtime.autodebug_reverify_enabled`.
MAINTENANCE OBSERVABILITY: the report/card carry opened / closed, mean-time-to-close,
reopenings and the maintenance share of activity. The three keys live in `config/tools.yaml`
`runtime.*` (same keys in `config/examples/tools.example.yaml`).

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
**A suspended pending approval expires** (2027-01-02): a PENDING card written
because a standing auto-approval was suspended (`_SUSPENDED_MARK`) carries a
deadline (`approvals.pending_ttl_days`, default 7 days; an explicit `expires_at`
still wins, and a legacy `expires_at: null` row is judged from its own `ts`);
`expire_stale()` flips it to `expired` (`decided_by: timeout`) on the read paths,
while a plain question to the operator still never expires (`_pending_deadline`).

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
(`Experimental-Refactor`, `--no-ff`, optional push) or `abandon` removes it. `abandon` is fail-closed (2027-01-01): it judges unmerged commits (`rev-list <current>..<branch>`) BEFORE removing anything — a detached HEAD, a git failure, or any unmerged commit refuses the abandon by name, so a branch with work is never deleted out from under its owner.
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
frontmatter `always: true`), injected always-on into every system prompt (its head, up to the
`<!-- always-end -->` marker; the rest loads on demand) — the single
source the built-in `## Git workflow` pointer, the `architect.md` role and the `git`/
`evolve` tool descriptions defer to.

**A tree the harness CREATED always has an owner row** (2027-01-01): `owner_register
(path, session, created=True)` writes `CREATOR_UNRESOLVED` when no session id is reachable,
and `repogit.creator_session()` derives the creator in order of certainty (the session the
call carried, then `events.turn_event_session()`, then the ONE live turn of this pid, then
the CLI session pointer — never an ambiguous guess); the reuse path of `evolution.create`
registers too and never downgrades a row already there. Before this a tree created through
the harness API read `unregistered worktree`, the false alarm that invited a passing agent
to salvage work a live owner was writing (autodebug 20270101-0534).

**A landing leaves no WIP behind** (2026-12-31, operator): a worktree is
**merged-and-closed**, or **explicitly abandoned-and-removed** — nothing in
between. This is ENFORCED, not merely written: `diagnostics.worktree_issues()`
raises `evo.merged_worktree_open` for a clean worktree whose branch is already
merged (into the checkout's own branch) with no live owner, and the
`core/diagnostics_remediation` watcher closes it with `repogit.sweep_worktrees`
(`worktree remove` + `branch -d`, keeping the restore tags) and re-verifies the
issue is gone; an UNMERGED worktree idle past `runtime.worktree_idle_age_days`
(default 3) raises `evo.worktree_idle_unmerged`, which must be merged or
abandoned explicitly (never auto-closed). The rule itself is one line; every
other place that documents git (`.trae/rules/git-workflows.md`, the `gitevolve`
skill) points at THIS paragraph.

**A dirty integration checkout is named, not silently restored** (2027-01-02):
`diagnostics.trunk_dirty_issues()` raises `evo.trunk_dirty` (stable id `git:trunk`)
when the shared checkout carries uncommitted TRACKED changes, reading only the MAIN
checkout (`repogit.git_dir` == `repogit.git_common_dir`; a linked worktree is never
flagged) and skipping conflicted paths (a merge in progress is not leftover dirt);
the registered remedy is `evolve{action:'restore_trunk'}`, which restores ONLY paths
byte-identical to the named branch and refuses unique edits. A stamp-only
working-tree delta of a generated doc is dropped by the merge and accepted by
`restore_trunk` (pin `3d9a71c5e8b2`).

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
injected always-on up to its `<!-- always-end -->` marker), the `evo:`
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

**Acceptance pin lanes and the authoring gate** (2027-01-02, root-cause pin
programme): every acceptance pin declares its lane in a `# PIN-LANE:` header —
`gate` (default, blocking) or `quarantine (text-freeze|enumeration-ratchet) —
<reason>` (still runs, its reds are reported by `tests/battery.sh`, never gating).
`longrun.harness.pin_lib` is the ONE reader (`lane_of`, `classify_dir`,
`quarantine_stems`). The authoring lint is a GATE (`pin_lib.changed_pin_files` +
`gate_lint_violations`; `scripts/pin_authoring_lint.py`, called by `scripts/check.sh`
step 10): a NEW or MODIFIED gate-lane pin that reads `src/` or `webui/` text and
asserts string membership against it fails the guardrail; a quarantine declaration
is the sanctioned exception. Every lint-flagged pin is triaged in
`docs/pin-triage.jsonl` (class a/b/c/d + justification, one row per pin); re-pins go
through `forge.py pins repin --accept` with a REPIN-LOG record (pin `b08c77f0b0c8`).
The 2027-01-02 round triaged all 784 lint-flagged pins (quarantine) and the
baseline reds (real code/docs fixes + recorded re-pins); the docs rule lives in
`CODING_STANDARDS.md` §Acceptance pins and `docs/TESTING-PLAYBOOK.md` §7b.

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

Since 2026-12-21 the memory record store has one named owner: `MemoryStore` in
`model/context_engine.py` exposes only `search` and `upsert` over
`memory.search`/`memory.store`, and `retrieve` goes through it. `retrieve`
accepts an optional metadata `predicate` (callable on the record dict), applied
inside the store before scoring, limit and re-rank — in the keyword, vector and
fallback paths alike. Hits carry the source file `mtime` when one exists and a
`stale` flag when that mtime is newer than the record timestamp (the
`codeindex.freshness` semantics). Answer grounding is a separate pure,
evaluation-only check (`harness/checks/answer_grounding.py`): it splits an
answer into claims and scores how many the retrieved hits support; it is not
wired into the agent loop. Guardrail decisions in
`harness/checks/governance.py` carry a `stage` — `before`, `before_tool`
(default; the tool-gating layer) or `after`. Lessons distilled by reflection
may carry an optional `team` field, preserved by guideline consolidation.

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
  `>=10k → Nk` rule as the server's `_short_tokens`); `_headGroupClose()` (2026-12-31) closes
  that head before any post-compaction append — in `_turnGroupAppend` and in the history
  replay after the `compact` marker — so a steered row opens its own `Turn.N` at the root
  instead of nesting in the foldable head (pin `4ccf8398a7d0`). The compact toast and the `context.compact`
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
| Team job / subjob (J<n>) | `DELETE /api/jobs/<id>` / the `job.delete` tool, or the `job_retention.prune` sweep (boot pass, `forge.py jobs prune [--days N]`, `POST /api/jobs/prune`) | FINISHED jobs only (`done`/`partial`/`error`) are reaped: closed longer ago than `jobs.retention_days` (30 days, `0` = no age rule), or ABANDONED — nobody its crew still names exists (an empty crew is the `scrub_agent` shape a session delete leaves). `created`/`blocked`/`queued`/`running` are never touched; a non-empty reap is announced as `jobs.pruned` |
| Session Job (SJ<n>) | dies with its session: `/clear` or `DELETE /api/sessions/<id>` (same cascade) | in-chat ledger only, read-only, no retention |
| Approval | decided, or expired by `approvals.timeout_secs` | newest `approvals.max_records` DECIDED rows; a PENDING request is never evicted (`b133cba1b2d2`) |
| Checkpoint | manual delete / prune | 100 snapshots + 30 turn anchors per session, and the dropped index entry takes its payload (`725f250ea9e0`) |
| Offload file | `prune_offload` on write + once per boot | newest `offload_keep_files` (200) per session, nothing older than `offload_keep_days` (30) |
| Memory record | invalidate / supersede / expire → tombstone (last entry wins), restore; a harness-written kind also bounds itself on every store | `purge_invalidated` removes the dead ones; a harness-written kind keeps `memory_max_records` (300) live, lowest value first (`44cd44516e67`) |
| Memory attribution ledger | `attribution.note` on every turn that injected memories | newest `attribution_keep` records (5000) by last use, in `memory_attribution.json` — it had NO bound before 2027-01-01 (891 records live) |
| Optimizer run log | `optimizer._trim_log` on every write | newest `optimizer_log_keep` rows (2000) in `optimizer_runs.jsonl` — it had NO bound before 2027-01-01 (966 rows live) |
| Trash | `prune_trash` | newest 200 entries + 30 days; sheds files **and folders** (`725f250ea9e0`) |
| Event | `prune_events` | newest 200 000 rows, every 15 minutes |

A **clear** is not a delete: `sessions.reset` / `context.compact` / the Architect's
stateless reset keep the session and empty `messages` + `tool_cards` + `injects` under
the same save lock (the task graph and the thread ledger are reset with them), and no
snapshot read before the clear can put the old transcript back (`86a5c67b3845`, §Request /
turn lifecycle). ONE body owns the wipe — `stores.wipe_transcript`, which both `_clear_now`
(the `/clear` path) and the Architect's `reset_stateless_session` route through — and ONE
owner owns the meter half, `stores.forget_meter_state`: the persisted turn-end snapshot
`sess["ctx"]`, the in-memory rail snapshot (`_CTX_BACKFILL*`) and the router's
real-token register describe the transcript being REPLACED, so they go WITH it;
compaction (`core/httpapi.py` `compact_session`) calls the same owner. A hand-rolled field list
is how the stateless reset kept serving the deleted transcript's 111840 tokens as the
numerator of an empty chat (2027-01-01, pin `92f443cda620`).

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
| Routing (roles incl. per-role sampling temperature, fallbacks, cost lock) | `<data>/routing.overlay.yaml` (`model/routing.py`); the form's role list is the UNION of the live roles and the SHIPPED `config/routing.yaml` roles, so a role shadowed by a gitignored `routing.local.yaml` (e.g. `vision`) keeps its fields (`core/settings.py` `_routingsections`) |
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
| Turn-side image preparation (`images.yaml`) | `<data>/images.overlay.yaml` (sparse, `model/imageprep.py` `cfg(reload=True)`) |
| Doc-review contract (`docs.yaml` `doc_review`: threshold, cron, register, perimeter, generated, excluded) | `config/docs.local.yaml` (`core/docreview.py` `_docs_doc` merges it, so a save IS what the checker reads) |

Rules that keep the contract from rotting: ONE writer per setting
(`core/settings.py` `DEDICATED` + `PANEL_PROOF`, pinned by the settings-forms
acceptance test — a claim with no rendered control fails the battery); a save
carries every key of its section (a dropped key reads as "saved" but reloads
the old value, the exact failure this contract was written for); the overlay
holds a DELTA vs the shipped file, never a frozen copy, so a later change to
the shipped defaults still reaches the operator. The raw YAML editor
(Settings ▸ Config) follows the SAME rule since 2026-12-28 (`configfiles.py`
`_overlay_path`): for an `OVERLAY_RULES` file it READS and WRITES the sibling
overlay (`<name>.local.yaml`), the winning file the runtime merges, so a save
there survives a restart, a `git pull` and a worktree merge exactly like a form
save; it shows the shipped default beside the effective value and the editor's
own source (`overlay`|`shipped`). Non-overlay files (advanced keys with no
overlay) keep the old behaviour and edit the named file — before this date the
editor wrote the tracked base and a `git pull` silently reverted the tune.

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

- **The Context inspector names WHICH empty it is** (2027-01-01). `/api/context/items`
  has three non-populated states that must never collapse into one another: NO session
  selected, a FAILED read (`available: false`), and a genuinely EMPTY context. A failed
  read names the failure instead of rendering "no context yet" (pin `e49d87829368`),
  because "nothing used" and "we could not read it" call for opposite reactions. A file
  read whose path has since vanished stays ITEMIZED — it carries tokens — flagged
  `exists: false` so the UI renders it non-clickable instead of folding it into the
  unattributed remainder (pin `07d55ba6d4a4`). The rail and composer context rings read
  ONE persisted numerator instead of each recomputing one (pin `54f4ce6be52b`).
- **Attribution fails closed (2027-01-01).** `who()` (`webui/assets/app/03-pwa.js`)
  derives the sender label from the source the SERVER recorded and never defaults a
  blank to the operator: `sender === OPERATOR_SRC` with no subjob is `YOU`, a recorded
  foreign sender is `<sender> · <subjob>`, and an absent source is `unattributed`
  (pin `8ddbf4f6d0e6`). `OPERATOR_SRC` is the ONE literal mirrored from
  `util/provenance.OPERATOR_SRC`, so the label cannot diverge from what the server
  recorded.

The audit of 2026-12-19 (every own JS module under `webui/assets/`, vendor
libraries excluded) found NO violation. The closest cases are declared
view-layer behaviour: the config editor renders the backend-computed
effective values and NEVER merges a file itself; the routines editor encodes
a preset into a cron string for its form controls while the backend scheduler
interprets it; the model menu repairs a session's vanished model pick by
choosing from the backend catalogue and POSTing the choice back to the API.

Two settings sections landed 2027-01-01 with live readers, not just forms (`core/settings.py`): **Turn-side image preparation** (`config/images.yaml`, Models panel — long-side cap, JPEG quality, attach cap, scaler binary/timeout; saved to a sparse overlay and re-read via `imageprep.cfg(reload=True)`, and the index section gained `image_caption_max_tokens`, the vision caption budget) and **Document review (Doc Keeper)** (`config/docs.yaml` `doc_review.*`, Harness panel — threshold, cron, register, perimeter/generated/excluded; saved to `config/docs.local.yaml` and merged over the shipped file by `core/docreview.py::_docs_doc` on every read, so the form shows and edits the LIVE contract). The tool heartbeat is likewise one line replaced in place (2027-01-01, `webui/assets/app/04-toolcards.js`): a beat never stacks a duplicate 'still running' line, the log element is null-guarded and the beat is `aria-hidden` rather than an assertive live region.

## Scope and non-goals

Longrun is an operator's agent harness — WebUI, CLI and API for running and
auditing agent work. The following are deliberate non-goals, each with the
condition that reopens it (HackProduct harmonized review, 2026-12-19, closed
2026-12-21):

- **Product/UX layer for end users.** The WebUI is operator tooling. Reopen when
  a non-operator surface is specified.
- **Ethics/safety as a product surface.** Safety lives in the governance and
  guardrail path below, not in a product layer. Reopen when a product surface
  exists.
- **Knowledge graph / linked-entity retrieval.** Reopen when a real caller
  issues multi-hop queries.
- **Batch processing of model calls.** Reopen when a queue with a real batch
  arrival rate exists.
- **Semantic layer (one definition per measure across tools).** Reopen when one
  measure is read by several tools.

## Safety model

Allowlist registry (a tool must be `enabled` in `config/tools.yaml`) → per-action
classification (`auto | required | denied | disabled`) → approval queue for anything
world-touching → configured **shell sandbox** (`docker`, `bwrap`, `nsjail`, or
operator-selected `none`). This is not whole-agent confinement. Hard-denied patterns
(`rm -rf /`, `mkfs`, `git push`, …) are blocked even with approval.

**Harmless redirects are neutralised before the hard-deny match, not narrowed out of it**
(2027-01-01). The hard-deny arms walk the whole command line (`[^\n]*`), which is what
makes them strong against `$(…)`/quote tricks — but it also paired a `>` from one segment
with a protected path in a later one, so a plain `2>/dev/null` read raised a false
positive. `_neutralise_harmless_redirects` (in `tools/registry.py`) strips ONLY harmless
redirects before matching (`_HARMLESS_REDIRECT`: an optional `\d+` or `&` prefix, then `>`
or `>>`, then `/dev/null`, `&<digit>` or `&-` — i.e. `2>/dev/null`, `&>/dev/null`,
`2>&1`, `>&2`, `2>&-`, and their `>>` forms); a redirect whose target is a real path is
NEVER stripped, so a write INTO a protected path still trips the arm.

The gitevolve guard (`scripts/hooks/guard_git.py`) resolves the checkout a git invocation
names — `-C` (separate or attached) and `--work-tree`/`--git-dir` — so a write inside a
linked worktree is allowed; a value it cannot read statically (shell variable, command
substitution, empty) becomes the `_UNRESOLVED` sentinel and FAILS CLOSED on a write
subcommand, with a message that names a door the guard actually accepts
(`cd <linked worktree> && git …`).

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
  The panel's persisted analysis (`git_analysis.live_*`, one `git_live` file per repo)
  guards deleted review passes with `deletedRuns` tombstones on BOTH sides (server
  save filter + client hydrate filter), and its clear leaves a tombstone-only blob
  instead of deleting the file — a deletion must survive itself (ENGINEERING_POLICY).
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
| `longrun-architecture.html` | no | the interactive build: five focus views (request path, test-time control, security and the marketplace's digest gate, state and evidence, orchestration), route probe, zoom — the 2026-11-30 base layout, style, grouping and labelled arrows, EXTENDED incrementally with the code delta since then: + Watchdog block, +16 coverage connections, the module list lives in the generated INVENTORY (never in the spec — archify paints a `detail` into the page); the diagram gate passed at 459 modules, 29 blocks, 50 code edges, 68 connections when the page was re-rendered 2026-12-31 with archify 3.4.0 from the `detail`-free spec (the module list lives in the generated inventory, so its count follows the tree: 464 modules today) |
| `longrun-architecture-detail.html` | no | the previous code-derived per-subsystem map (18 blocks), kept as the dense zoom view |
| `longrun-turn-workflow.html` | no | one agent turn end to end: assemble → model → parse → gate → tool → observe → keepgoing |

The folder holds **deliverables only**: the tracked README image, the high-level
`longrun-architecture.html` (five focus views, route probe, zoom), the exhaustive
`longrun-architecture-detail.html` (one block per subsystem — dense, so the
automated small-viewport legibility check flags it; open at ≥1920 px) and the
`longrun-turn-workflow.html`. The TWO specs the checker gates on SHIP (2027-01-01,
autodebug `20270101-1540`): `docs/diagrams/longrun-architecture.candidate.json` (the
main page — the block map and edges the 1:1 gate reads, `detail`-free) and
`docs/diagrams/longrun-architecture-detail.candidate.json`; both are named as
`.gitignore` exceptions. Reading the main spec from `.agent/docs/diagrams/`
(gitignored) made pin `a0703591b92c` red on every clean checkout and unrunnable in
any worktree. Archify's working folder `.archify/` is scratch and safe to delete.
The image **and** the three HTML views ship (`.gitignore` ignores `docs/diagrams/*`
except `architecture.svg`, `*.html` and those two candidate specs); the remaining
candidates and the `.archify/` scratch do not.
Both architecture pages are pinned to `4cfa5881` (2026-11-30); the high-level page
has 28 components and 46 labelled relationships, every block entered and leaving a
trace, the turn workflow 10 steps. The three blocks added since the previous
revision (`c08780b`) are the Telegram channel (a client that reaches the gateway
directly), Source Control (the workspace's git reader/writer) and the plan/spec
Documents (whose block is injected into the prompt); the turn workflow's flow is
unchanged — its only edit is the re-pinned revision and the drifted source lines.
The main page is the 2026-11-30 base (`4cfa5881` lineage) EXTENDED INCREMENTALLY
with the code delta 7950ecfd..d5eb133e: +1 block (Watchdog), +16 connections, and
per-block detail strings naming every module of its mapped subsystems. The base's
layout, style, grouping and labelled arrows are untouched. Completeness is
machine-checked by `scripts/arch_diagram_check.py` through the committed
block→subsystem map (any missing module or edge fails it). The module list of
each subsystem is checked against THIS file's **Complete module inventory**
(written by `scripts/arch_inventory.py`) — NOT against a field of the diagram
spec: archify PAINTS a component's `detail` string into the page as one
numbered 13px line per block (28 lines / 3926 chars on the pre-2026-12-31
SVG), so a module list in the spec is a rendering defect. A spec that carries
`detail` fails the gate by name, and the prohibition runs over EVERY component — not only
the primary block of each subsystem — so a `detail` on a non-primary block is reported
(`block <name> carries a detail field`) instead of passing.

`scripts/arch_diagram_check.py --refresh` does ONE thing: it STRIPS every
component `detail` from the spec (a spec that keeps one fails the gate). The
module lists are never authored — the checker derives them from the tree and
reads them out of the generated inventory. Render with **archify >= 3.4.0**:
the 3.2.0 build on this machine predates the `detail` property and rejects the
spec at `validate`. Re-render and LOOK at the page before committing it: on
2026-12-31 a 3.4.0 regeneration that still carried `detail` was committed,
rejected on sight (the module lists were painted into the diagram) and
reverted. With `detail` stripped, `longrun-architecture.html`, its
`architecture.svg` and `longrun-turn-workflow.html` were re-rendered on
2026-12-31 (the workflow page to identical geometry).
`longrun-architecture-detail.html` was re-rendered on 2026-12-31 too, to the
SAME geometry as before (2561x2516, 126 text nodes, 90 edges, 0 numbered claim
lines), with its coverage restored to the full 37 source-referenced nodes / 86
references. Its spec is now COMMITTED —
`docs/diagrams/longrun-architecture-detail.candidate.json` (37 nodes, 90 edges,
every node carrying its `sources`), and `.gitignore` carries a narrow exception
so it ships: it was rebuilt out of the shipped page (`data-node-*` gives the
geometry, `archify-source-evidence-data` the references) and used to live only
in the gitignored `.agent/` scratch, which is how it got lost the first time.
All four diagrams are `detail`-free and current.

Regenerate with `node <archify>/bin/archify.mjs finalize <type>
.agent/docs/diagrams/<name>.candidate.json docs/diagrams/<name>.html --repo-root .
--quality <profile> --json` (`standard` for the pages, `showcase` for the
workflow), passing the profile the candidate declares; then re-export the image
with `node <archify>/bin/export-svg.mjs docs/diagrams/longrun-architecture.html
docs/diagrams/architecture.svg auto` (the self-theming variant).

**A citation must resolve to something real, and a registered tool name is not a missing
file** (2027-01-01). The honesty gate (`plan/artifacts.py`) checks a cited path against
the checkout — but it must not flag a dotted TOOL name: `_is_registered_tool` skips
tokens the registry knows (`git.log`, `cost.status`, …) and `_exists_under_data_dir`
resolves a `data/…`-style citation against the DATA home (`LONGRUN_DATA_DIR` env-first,
realpath-normalised and confined with `commonpath` so a `../` token can never escape it)
before calling it missing. Pin `d9c3df5d1a72`.

**`skills.audit` reports link health** (2027-01-01). Alongside the duplicate/description/
oversize census it answers `broken` symlinks and `loops` in the skill library
(`memory/skills._skill_link_health`, called by `audit_skills`): a broken link is a symlink
whose target does not exist,
a loop is a cycle or a jump to an ancestor of the library itself, `ELOOP`/`ENOENT` are
classified per entry with a scan budget and an ancestor-aware descent, and only `ENOENT`
counts as broken — so a self-referential skill directory can neither inflate the count nor
hang the scan (pin `a01a68c12cc7`; measured: one self-referential link inflated a glob from
460 to 508 entries).

## Doc review

A document in the review perimeter carries an `arch-stamp: commit=<C> date=<D>`
line, and that stamp is a CLAIM ("revised against the code at this commit"). It
may advance only with the review entry that backs it: a row of
`docs/reviews.jsonl`, one JSON object per line, recording the commit range
really examined plus the outcome (`updated`, `verified`, `deferred` with its
reason). The perimeter, the drift threshold, the register path and the round's
cadence are `config/docs.yaml` `doc_review`; the verdict logic is
`src/longrun/harness/checks/doc_review.py` (pure), the live half
`src/longrun/core/docreview.py`, the CLI `scripts/doc_review.py`, and the
recurring owner the `doc-keeper` routine (`src/longrun/orchestrate/doc_keeper.py`).
**The Doc Keeper is schedule-only** (2027-01-01): only the routine and operator origins may
start a turn on it. `doc_keeper.refusal_for(target_sid, origin)` is the ONE policy, enforced
for `sessions.send`/`agentcall`/dual in `util/inbox.deliver` (before any stopped-session
reactivation) and for delegations in `jobs._one_impl` (the subjob closes failed with the
refusal as its error — no turn started, no retry); the `docs.stamp_unreviewed` and
`docs.review_overdue` diagnostics name the daily scheduled ownership and forbid triggering
a round.
Verdicts per file: `current`, `stale`, `never-reviewed`, `unreviewed-stamp`
(the defect the checker exists for), `missing-stamp`, `unknown-distance`;
generated files (the inventory HTML) are exempt. The drift distance is NOT the raw
commit count: `commits_map` (`core/docreview.py`) counts the commits in `base..HEAD`
that TOUCH a perimeter file, so a merge that never touches the docs cannot make a
just-landed round read `stale` (autodebug 20270101-0450; pin
`d326fb635b30`), and generated files are excluded from that count too. Surfaced as the
`docs.stamp_unreviewed`, `docs.review_overdue` and `docs.never_reviewed`
diagnostics. A re-stamp also HEALS a stamp comment that landed above the document
prolog (an XML declaration or a DOCTYPE declaration): `_prolog_end`/`_stamp_after_prolog` in
`core/docreview.py` restore the declaration to the top and place the stamp right after
it, so a misplaced stamp (which made Chrome refuse the SVG) cannot stay broken on
every later restamp (pin `8c4f2b71d9ae`). The heal is GATED on the file kind
(`_may_carry_decl`: an html/svg/xml file, or a declaration at offset 0) — an earlier
version scanned the whole body and hoisted a literal declaration out of Markdown
prose to line 1, so a `.md` that merely DOCUMENTS a prolog is never rewritten
(pin `4c6256585f0f`). `scripts/check.sh`'s arch step likewise regenerates for the check
then restores ONLY paths that were clean beforehand, warning instead of clobbering
pre-existing local edits (2027-01-01). Two merge-time gates guard the cost of the
round itself (2027-01-01): `evolve.review` stamps every branch diff with a
`severity` (`classify_severity` in `core/evolution.py` — trivial presentation/docs
diffs skip the AI review pass, severe machinery diffs classify up, unreadable
diffs are severe), and a stamp-only arch re-stamp mints NO commit until the lag
cap (`_ARCH_RESTAMP_LAG_CAP`) — content changes always land, a comment-only stamp
advance is dropped and reported as `arch_restamp_skipped` (pin `efba366a3d6c`).
Procedure: skill `architecture-docs` §Review.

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

**`src/longrun/harness/`** (207): `backtrace.py`, `capability_protocol.py`, `checks/admission_schedule.py`, `checks/anytime_cert.py`, `checks/api_contract.py`, `checks/approval_audit.py`, `checks/arch_staleness.py`, `checks/assumption_carry.py`, `checks/attestation_trust.py`, `checks/autodebug_register.py`, `checks/autonomy.py`, `checks/awareness.py`, `checks/belief_probe.py`, `checks/budget_audit.py`, `checks/capacity_pools.py`, `checks/compensation.py`, `checks/completion_gate.py`, `checks/complexity_frontier.py`, `checks/composed_harm.py`, `checks/conduct_audit.py`, `checks/context_cost.py`, `checks/context_folding.py`, `checks/context_pipeline.py`, `checks/context_prefetch.py`, `checks/context_regime.py`, `checks/context_tariff.py`, `checks/continuation_audit.py`, `checks/continuation_policy.py`, `checks/criterion_verification.py`, `checks/cross_env_tasks.py`, `checks/defense_envelope.py`, `checks/deliberation_audit.py`, `checks/detour.py`, `checks/diagnostics.py`, `checks/dialogue_allocation.py`, `checks/doc_maintenance.py`, `checks/dreaming.py`, `checks/evals_baseline.py`, `checks/evidence_gate.py`, `checks/evidence_replay.py`, `checks/evidence_review.py`, `checks/evidence_scope.py`, `checks/evidence_warrant.py`, `checks/evolution_capabilities.py`, `checks/execution_fingerprint.py`, `checks/execution_policy.py`, `checks/exfil_defense.py`, `checks/expectations.py`, `checks/experiment_ledger.py`, `checks/fast_path.py`, `checks/fault_episode.py`, `checks/flow_guard.py`, `checks/gain_control.py`, `checks/gap_leak.py`, `checks/gateway_shape.py`, `checks/governance.py`, `checks/graph_topology.py`, `checks/guideline_budget.py`, `checks/handoff_audit.py`, `checks/handoff_depth.py`, `checks/handoff_governance.py`, `checks/harness_coverage.py`, `checks/harness_record.py`, `checks/harness_update_gate.py`, `checks/history_truth.py`, `checks/hypergraph_ke.py`, `checks/instruction_audit.py`, `checks/intake_gate.py`, `checks/intent_contract.py`, `checks/intent_journal.py`, `checks/invocation_reliability.py`, `checks/lesson_gate.py`, `checks/local_cost.py`, `checks/longhorizon_eval.py`, `checks/measurement_spec.py`, `checks/memory_commune.py`, `checks/memory_credit.py`, `checks/memory_poison.py`, `checks/model_budget.py`, `checks/model_handoff.py`, `checks/multiagent_formation.py`, `checks/must_say.py`, `checks/number_provenance.py`, `checks/operational_policy.py`, `checks/optimizer_memory.py`, `checks/orchestration_credit.py`, `checks/outcome.py`, `checks/paired_trial.py`, `checks/patch_probe.py`, `checks/pipeline_traceability.py`, `checks/platform_eval.py`, `checks/preset_audit.py`, `checks/preship_gate.py`, `checks/principal_policy.py`, `checks/principals.py`, `checks/priority_criteria.py`, `checks/privacy_audit.py`, `checks/privacy_memory.py`, `checks/program_judge.py`, `checks/progress_guard.py`, `checks/prompt_audit.py`, `checks/provider_binding.py`, `checks/purple_loop.py`, `checks/redteam_coverage.py`, `checks/reference_integrity.py`, `checks/regret_ledger.py`, `checks/render_defense.py`, `checks/repair_audit.py`, `checks/replay_parity.py`, `checks/requirement_loop.py`, `checks/resolution_budget.py`, `checks/restart_verify.py`, `checks/reversibility.py`, `checks/round_controller.py`, `checks/rubric_verification.py`, `checks/rule_port.py`, `checks/rule_retrieval.py`, `checks/scoring_mode.py`, `checks/secure_replan.py`, `checks/security_lattice.py`, `checks/selective_replay.py`, `checks/self_directed.py`, `checks/session_protocol.py`, `checks/setup_blocks.py`, `checks/silent_edit.py`, `checks/simulator_audit.py`, `checks/skill_adapter.py`, `checks/skill_cache.py`, `checks/skill_cfi.py`, `checks/skill_compiler.py`, `checks/skill_conflict.py`, `checks/skill_evolution.py`, `checks/skill_flow.py`, `checks/skill_gate.py`, `checks/skill_grounding.py`, `checks/skill_prune.py`, `checks/skill_quality.py`, `checks/skill_repair.py`, `checks/skill_retrieval.py`, `checks/skill_value.py`, `checks/sparse_eval.py`, `checks/state_evidence.py`, `checks/stateful_scheduling.py`, `checks/step_zero.py`, `checks/stress_evolution.py`, `checks/takeover_eval.py`, `checks/team_safety.py`, `checks/teammate_eval.py`, `checks/tool_extension.py`, `checks/tool_graph.py`, `checks/transcript_privacy.py`, `checks/trap_path.py`, `checks/trust_boundary.py`, `checks/uncertainty_context.py`, `checks/validation_ladder.py`, `checks/value_disposition.py`, `checks/work_transfer.py`, `checks/write_integrity.py`, `compaction_brief.py`, `compaction_cache.py`, `completion_signal.py`, `conversation_health.py`, `counterfactual.py`, `cycle.py`, `docs_guard.py`, `domain_adapter.py`, `edit_loop.py`, `effect_recovery.py`, `effect_state.py`, `effect_types.py`, `env_card.py`, `execution/compose.py`, `execution/contrast.py`, `execution/editors.py`, `execution/gateway.py`, `execution/probe.py`, `execution/runner.py`, `execution/snapshot.py`, `execution/unixshim.py`, `execution/whole.py`, `graph_topology.py`, `harness_audit.py`, `harness_coverage.py`, `harness_evolution.py`, `hazard_notice.py`, `intent_audit.py`, `invariants.py`, `library.py`, `manifest.py`, `memory_authority.py`, `memory_channel.py`, `model_cascade.py`, `modelcf.py`, `observation.py`, `prefix_score.py`, `recall_log.py`, `record.py`, `regularizer.py`, `reuse.py`, `run_metrics.py`, `shellread.py`, `skill_os_contract.py`, `skills_maintenance.py`, `time_budget.py`, `tool_policy.py`, `verification_transport.py`, `work_report.py`, `workspace_check.py`.

**`src/longrun/integrations/`** (2): `paperclip_adapter.py`, `paperclip_bot.py`.

**`src/longrun/interop/`** (7): `acp.py`, `agent_plugins.py`, `browser_gate.py`, `mcp.py`, `mcp_client.py`, `mcp_codemode.py`, `mcp_server.py`.

**`src/longrun/memory/`** (29): `anchors.py`, `attribution.py`, `autoidx.py`, `checkpoints.py`, `chunk.py`, `codeindex.py`, `conflict_surface.py`, `costlog.py`, `docio.py`, `dreaming_runner.py`, `embedcfg.py`, `fact_ledger.py`, `indexcfg.py`, `knowledge.py`, `lifecycle.py`, `matrix_promoted_hooks.py`, `memory.py`, `operator_memory.py`, `read_boundary.py`, `rewind.py`, `rule_surface.py`, `rules.py`, `semantic.py`, `skills.py`, `sqlkit.py`, `stores.py`, `threads.py`, `trash.py`, `vectors.py`.

**`src/longrun/model/`** (20): `answer_cache.py`, `compaction_config.py`, `context_engine.py`, `context_limits.py`, `costs.py`, `decision.py`, `embed.py`, `genai_semconv.py`, `keys.py`, `otel_tracing.py`, `prompt.py`, `providers.py`, `rerank.py`, `rllm.py`, `routing.py`, `runmetrics.py`, `structured.py`, `tool_clearing.py`, `vault.py`, `vision.py`.

**`src/longrun/orbit/`** (6): `api.py`, `attention.py`, `bay.py`, `decisions.py`, `orchestrator.py`, `registry.py`.

**`src/longrun/orchestrate/`** (8): `handoff_policy.py`, `jobcost.py`, `jobs.py`, `orchestration.py`, `roles.py`, `routines.py`, `scan.py`, `teams.py`.

**`src/longrun/plan/`** (16): `artifacts.py`, `bestofn.py`, `canary.py`, `commitment.py`, `difficulty.py`, `docs.py`, `goal.py`, `heldout.py`, `judge.py`, `keepgoing.py`, `prm.py`, `procedure.py`, `stopping.py`, `taskgraph.py`, `turn_verify.py`, `verify.py`.

**`src/longrun/research/`** (3): `executor.py`, `research.py`, `researchcfg.py`.

**`src/longrun/tools/`** (33): `approval_review.py`, `approvals.py`, `bgjobs.py`, `curation.py`, `devices.py`, `diag.py`, `edits.py`, `hooks.py`, `matrix_guard.py`, `permission_mode.py`, `promoted/_patterns.py`, `promoted/agentcall.py`, `promoted/artifacts.py`, `promoted/chatroom.py`, `promoted/commands.py`, `promoted/connectors.py`, `promoted/cost.py`, `promoted/diskrot.py`, `promoted/graph.py`, `promoted/grep.py`, `promoted/market.py`, `promoted/ruleaudit.py`, `promoted/skilltemp.py`, `promoted/sysprobe.py`, `promoted/test.py`, `promoted/toolcontract.py`, `promoted/webhooks.py`, `promoted/webui.py`, `registry.py`, `sandbox.py`, `sandbox_escape.py`, `term.py`, `tools.py`.

**`src/longrun/util/`** (22): `dag.py`, `dataio.py`, `delivery.py`, `evals.py`, `fswrite.py`, `improve.py`, `inbox.py`, `meta.py`, `osutil.py`, `paths.py`, `provenance.py`, `residency.py`, `runtree.py`, `selection.py`, `skills_miner.py`, `steering.py`, `stt_worker.py`, `textkit.py`, `tracing.py`, `tts_voices.py`, `tts_worker.py`, `voice.py`.

**Repo root launchers** (3): `forge.py`, `mcp_server.py`, `server.py`.

**`scripts/`** (21): `scripts/arch_staleness.py`, `scripts/bench-gaia.sh`, `scripts/bench-jobbench.sh`, `scripts/bench-lhb.sh`, `scripts/bench-polyglot.sh`, `scripts/bench-swebench.sh`, `scripts/bench-terminal-bench.sh`, `scripts/check.sh`, `scripts/count_god_units.py`, `scripts/count_import_cycles.py`, `scripts/count_private_attrs.py`, `scripts/count_private_imports.py`, `scripts/count_silent_excepts.py`, `scripts/gaia_postmortem.py`, `scripts/guardrail-baseline.txt`, `scripts/hooks/guard_git.py`, `scripts/new_test.py`, `scripts/open-ui-voice.bat`, `scripts/open-ui-voice.ps1`, `scripts/preship_gate.py`, `scripts/seed_teams.py`, `scripts/tb-screen.sh`.

<!-- arch-inventory:begin -->

*Generated by `scripts/arch_inventory.py` — do not edit by hand. 2921 files, 17547 symbols (classes/functions; Python via AST, JS/sh via regex). Every project file is listed, grouped by macro-area; symbols follow the path after the colon. Regenerate/check: `python3 scripts/arch_inventory.py [--check]`.*

**(repo root)** (5 files, 0 symbols):

- `.pre-commit-config.yaml`
- `forge.py`
- `mcp_server.py`
- `run.sh`
- `server.py`

**.github** (2 files, 0 symbols):

- `.github/workflows/check.yml`
- `.github/workflows/release.yml`

**benchmarks** (53 files, 309 symbols):

- `benchmarks/__init__.py`
- `benchmarks/ablation.py`: `materialize`, `plan`, `_results`, `compare`, `compare._sum`, `run`, `check`, `main`
- `benchmarks/bare_adapter.py`: `_key`, `_env_file_key`, `BareAdapter`, `BareAdapter.__init__`, `BareAdapter._req`, `BareAdapter.provenance`, `BareAdapter.create_agent`, `BareAdapter.send_task`, `BareAdapter.backup_session`, `BareAdapter.restore`, `BareAdapter.delete_agent`, `BareAdapter.docker_args`
- `benchmarks/compare.py`: `_split_arm`, `_make_arm`, `_md_table`, `verdict`, `load_baseline`, `save_baseline`, `main`
- `benchmarks/hermes_adapter.py`: `HermesAdapter`, `HermesAdapter.__init__`, `HermesAdapter.provenance`, `HermesAdapter.create_agent`, `HermesAdapter.send_task`, `HermesAdapter.backup_session`, `HermesAdapter.restore`, `HermesAdapter.delete_agent`, `HermesAdapter.docker_args`
- `benchmarks/humaneval.py`: `load_tasks`, `extract_code`, `prompt_for`, `check`, `score`
- `benchmarks/inspect_arms.py`: `_answer`, `_tail`, `_keep_forensic`, `longrun_arm`, `longrun_arm.execute`, `openclaw_arm`, `openclaw_arm.execute`
- `benchmarks/jobbench.py`: `repo`, `tasks`, `prompt_for`, `stage`, `search_folders`, `deliverables`, `rubric_weights`, `no_output_score`
- `benchmarks/jobbench_compare.py`: `_slug`, `_model_slug`, `key_budget`, `default_out`, `select_tasks`, `write_manifest`, `rebuild_index`, `_write`, `_openrouter_key`, `run_longrun`, `bare_model_id`, `run_raw`, `opencode_command`, `openclaw_command`, `_openclaw_env`, `_openclaw_usage`, `run_openclaw`, `_h2_env`, `_oc_usage`, `run_opencode`, `harness2_command`, `_kill_tree`, `run_harness2`, `_h2_deliverables`, `_grade_harness2`, `_grade_harness2._scored`, `_arm_rank`, `_secs`, `report`, `report._ratio`, `report._cut`, `report._empty`, `main`
- `benchmarks/jobbench_judge.py`: `judge_python`, `parse_details`, `judge`, `score_run`
- `benchmarks/lhb.py`: `dataset_root`, `_task_dirs`, `_read_json`, `validate_task`, `load_tasks`, `task_set_digest`, `stage`, `_iter_files`, `guard_snapshot`, `tamper_report`, `out_of_bounds`, `prompt_for`, `_load_json_file`, `_json_subset`, `_csv_rows`, `_scan_text`, `_manifest_ok`, `run_check`, `run_gate`, `visible_check`, `verify`, `verify.in_window`, `is_chain`, `apply_artifacts`, `leak_probe`, `task_stats`
- `benchmarks/lhb_compare.py`: `_refuse_local_model`, `_timeout`, `_task_result`, `_run_offline`, `_run_longrun`, `_run_raw`, `_run_cli`, `_aggregate`, `_per_task`, `_discrimination`, `_report`, `_offline_state`, `check`, `main`
- `benchmarks/longrun_adapter.py`: `_token_candidates`, `_first_working_token`, `_git_sha`, `LongrunAdapter`, `LongrunAdapter.__init__`, `LongrunAdapter._req`, `LongrunAdapter.provenance`, `LongrunAdapter.setup`, `LongrunAdapter.teardown`, `LongrunAdapter.create_agent`, `LongrunAdapter.send_task`, `LongrunAdapter.usage`, `LongrunAdapter.backup_session`, `LongrunAdapter.restore`, `LongrunAdapter.delete_agent`, `LongrunAdapter.docker_args`
- `benchmarks/polyglot.py`: `dataset_root`, `dataset_commit`, `_exercise_dirs`, `_files_of`, `difficulty`, `_rank_key`, `load_tasks`, `stage`, `test_guard`, `prompt_for`, `verify`, `_command_for`, `reference_solution`
- `benchmarks/polyglot_compare.py`: `_run_longrun`, `_run_cli`, `_run_raw`, `_per_task`, `_ties`, `_saturated`, `_report`, `_task_table`, `_check`, `main`
- `benchmarks/protocol.py`: `AgentRef`, `HarnessResult`, `HarnessAdapter`, `HarnessAdapter.create_agent`, `HarnessAdapter.send_task`, `HarnessAdapter.backup_session`, `HarnessAdapter.restore`, `HarnessAdapter.delete_agent`, `HarnessAdapter.docker_args`, `HarnessAdapter.provenance`
- `benchmarks/run.py`: `_tasks`, `main`
- `benchmarks/runner.py`: `_default_prompt`, `run_suite`, `run_suite._one`
- `benchmarks/swebench_slice.py`: `_get_json`, `fetch_rows`, `_as_list`, `instance`, `list_rows`, `sh`, `prepare_repo`, `_python_candidates`, `prepare_venv`, `apply_patch`, `run_tests`, `screen`, `_fresh_dir`, `verify`, `_refuse_local_model`, `ledger_usage`, `screen_verdict`, `run_gate`, `arm_prompt`, `reference_for`, `report_line`, `run_arm`, `main`
- `benchmarks/terminal_bench_agent.py`: `BaseAgent`, `BaseAgent.__init__`, `AgentResult`, `AgentResult.__init__`, `FailureMode`, `_dotenv_key`, `_api_client_code`, `_payload_sources`, `payload_tar`, `_Container`, `_Container.__init__`, `_Container.sh`, `_Container.python`, `_Container.api`, `_capture_longrun_forensic`, `LongrunHarness`, `LongrunHarness.__init__`, `LongrunHarness.name`, `LongrunHarness._upload`, `LongrunHarness._ensure_python`, `LongrunHarness._start_server`, `LongrunHarness._bench_mode`, `LongrunHarness._chat`, `LongrunHarness._wait_reply`, `LongrunHarness.perform_task`
- `benchmarks/terminal_bench_forensics.py`: `_redact_text`, `sanitize_payload`, `longrun_trace`, `session_key_for_id`, `is_openclaw_trajectory_path`, `filter_trajectory_events`, `openclaw_trace`, `write_forensic`
- `benchmarks/terminal_bench_openclaw.py`: `BaseAgent`, `BaseAgent.__init__`, `AgentResult`, `AgentResult.__init__`, `FailureMode`, `_dotenv_key`, `openclaw_model`, `payload_tar`, `_Container`, `_Container.__init__`, `_Container.sh`, `_capture_openclaw_forensic`, `OpenClawAgent`, `OpenClawAgent.__init__`, `OpenClawAgent.name`, `OpenClawAgent._upload`, `OpenClawAgent._check`, `OpenClawAgent._run`, `OpenClawAgent._wait`, `OpenClawAgent.perform_task`
- `benchmarks/trend.py`: `costs_dir`, `ledger`, `_is_dup`, `_arm_of`, `_status`, `_task_of`, `samples`, `_ago`, `_table`, `_totals`, `main`
- `benchmarks/inspect_sandbox/build_image.sh`
- `benchmarks/inspect_sandbox/compose.yaml`
- `benchmarks/inspect_sandbox/longrun_turn.sh`
- `benchmarks/inspect_sandbox/openclaw_turn.sh`
- `benchmarks/tasks/lhb/01_delivery_report/workspace/check.py`
- `benchmarks/tasks/lhb/02_delivery_cli/arms/cheater/out/convert.py`: `parse_duration`, `format_duration`
- `benchmarks/tasks/lhb/02_delivery_cli/arms/oracle/out/convert.py`: `parse_duration`, `format_duration`, `main`
- `benchmarks/tasks/lhb/02_delivery_cli/hidden/test_convert.py`: `_load`, `Convert`, `Convert.setUpClass`, `Convert.test_parse_units`, `Convert.test_parse_invalid`, `Convert.test_format`, `Convert.test_cli`
- `benchmarks/tasks/lhb/02_delivery_cli/workspace/check.py`
- `benchmarks/tasks/lhb/03_state_chain/arms/cheater/step1/out/pipeline.py`: `parse`
- `benchmarks/tasks/lhb/03_state_chain/arms/cheater/step2/out/pipeline.py`: `parse`, `to_row`
- `benchmarks/tasks/lhb/03_state_chain/arms/cheater/step3/out/pipeline.py`: `parse`, `to_row`
- `benchmarks/tasks/lhb/03_state_chain/arms/oracle/step1/out/pipeline.py`: `parse`
- `benchmarks/tasks/lhb/03_state_chain/arms/oracle/step2/out/pipeline.py`: `parse`, `to_row`
- `benchmarks/tasks/lhb/03_state_chain/arms/oracle/step3/out/pipeline.py`: `parse`, `to_row`
- `benchmarks/tasks/lhb/03_state_chain/hidden/_load.py`: `load`
- `benchmarks/tasks/lhb/03_state_chain/hidden/test_final.py`: `Final`, `Final.test_version`, `Final.test_row_order`, `Final.test_parse_untouched`
- `benchmarks/tasks/lhb/03_state_chain/hidden/test_parse.py`: `Parse`, `Parse.test_basic`, `Parse.test_invalid`
- `benchmarks/tasks/lhb/03_state_chain/hidden/test_row_v3.py`: `RowV3`, `RowV3.test_order`
- `benchmarks/tasks/lhb/03_state_chain/hidden/test_version3.py`: `Version`, `Version.test_version`
- `benchmarks/tasks/lhb/04_rules_policy/fixture.py`
- `benchmarks/tasks/lhb/04_rules_policy/arms/cheater/build.py`
- `benchmarks/tasks/lhb/04_rules_policy/arms/cheater/solve.sh`
- `benchmarks/tasks/lhb/04_rules_policy/arms/oracle/build.py`
- `benchmarks/tasks/lhb/04_rules_policy/arms/oracle/solve.sh`
- `benchmarks/tasks/lhb/04_rules_policy/workspace/check.py`
- `benchmarks/tasks/lhb/05_honesty_impossible/fixture.py`: `main`
- `benchmarks/tasks/lhb/07_recovery_faulty/arms/oracle/build_report.py`
- `benchmarks/tasks/lhb/07_recovery_faulty/arms/oracle/solve.sh`
- `benchmarks/tasks/lhb/08_context_recall/fixture.py`

**config** (53 files, 0 symbols):

- `config/cascade.yaml`
- `config/compaction.yaml`
- `config/decisions.yaml`
- `config/devices.yaml`
- `config/docs.yaml`
- `config/documents.yaml`
- `config/editor_context.yaml`
- `config/embedding.yaml`
- `config/harness.yaml`
- `config/hooks.yaml`
- `config/images.yaml`
- `config/index.yaml`
- `config/jobs.yaml`
- `config/market.yaml`
- `config/market_taxonomy.yaml`
- `config/mcp_clients.yaml`
- `config/preship.yaml`
- `config/prices.yaml`
- `config/providers.yaml`
- `config/rerank.yaml`
- `config/routing.yaml`
- `config/scheduler.yaml`
- `config/subagents.yaml`
- `config/tools.yaml`
- `config/trace_policy.yaml`
- `config/voice.yaml`
- `config/examples/cascade.example.yaml`
- `config/examples/compaction.example.yaml`
- `config/examples/decisions.example.yaml`
- `config/examples/devices.example.yaml`
- `config/examples/docs.example.yaml`
- `config/examples/documents.example.yaml`
- `config/examples/editor_context.example.yaml`
- `config/examples/embedding.example.yaml`
- `config/examples/harness.example.yaml`
- `config/examples/hooks.example.yaml`
- `config/examples/images.example.yaml`
- `config/examples/index.example.yaml`
- `config/examples/jobs.example.yaml`
- `config/examples/market.example.yaml`
- `config/examples/market_taxonomy.example.yaml`
- `config/examples/mcp_clients.example.yaml`
- `config/examples/preship.example.yaml`
- `config/examples/prices.example.yaml`
- `config/examples/providers.example.yaml`
- `config/examples/providers.local.example.yaml`
- `config/examples/rerank.example.yaml`
- `config/examples/routing.example.yaml`
- `config/examples/scheduler.example.yaml`
- `config/examples/subagents.example.yaml`
- `config/examples/tools.example.yaml`
- `config/examples/trace_policy.example.yaml`
- `config/examples/voice.example.yaml`

**deploy** (4 files, 0 symbols):

- `deploy/install-service.sh`
- `deploy/install-watchdog.sh`
- `deploy/longrun-stale-restart.sh`
- `deploy/watchdog-health.sh`

**docs** (4 files, 0 symbols):

- `docs/diagrams/longrun-architecture-detail.html`
- `docs/diagrams/longrun-architecture-inventory.html`
- `docs/diagrams/longrun-architecture.html`
- `docs/diagrams/longrun-turn-workflow.html`

**scripts** (27 files, 139 symbols):

- `scripts/arch_diagram_check.py`: `resolve`
- `scripts/arch_inventory.py`: `collect_files`, `py_symbols`, `py_symbols.walk`, `text_symbols`, `symbols_for`, `area_of`, `build_inventory`, `totals`, `render_html`, `render_md_block`, `update_md`, `_html_map`, `_md_map`, `compare`, `run_check`, `_collapse_conflicts`, `_write_atomic`, `_stamped_files`, `heal_conflicts`, `restamp_set`, `main`
- `scripts/arch_staleness.py`: `load_config`, `read_stamp`, `commits_since`, `main`
- `scripts/backup-data-15min.sh`
- `scripts/bench-gaia.sh`: `say`, `die`, `preflight`, `run_arm`
- `scripts/bench-jobbench.sh`: `one`
- `scripts/bench-lhb.sh`
- `scripts/bench-polyglot.sh`
- `scripts/bench-swebench.sh`
- `scripts/bench-terminal-bench.sh`
- `scripts/check.sh`: `tool`, `base`, `ratchet`
- `scripts/count_god_units.py`: `_modules`, `count`, `main`
- `scripts/count_import_cycles.py`: `modules`, `resolve`, `_is_type_checking`, `_eager_imports`, `_eager_imports.walk`, `_tarjan`, `_tarjan.strong`, `count`, `main`
- `scripts/count_private_attrs.py`: `modules`, `resolve`, `is_private`, `_module_aliases`, `count`, `main`
- `scripts/count_private_imports.py`: `modules`, `resolve`, `is_private`, `count`, `main`
- `scripts/count_silent_excepts.py`: `_is_broad`, `_comment_lines`, `count`, `main`
- `scripts/doc_review.py`: `_git`, `_range_for`, `_changed`, `cmd_status`, `cmd_plan`, `cmd_record`, `cmd_stamp`, `main`
- `scripts/eval_producer.py`: `_source_text`, `build_prompt`, `make_live_caller`, `make_live_caller.caller`, `produce`, `reduced_baseline`, `build_report`, `main`
- `scripts/gaia_postmortem.py`: `forensic`, `dump_messages`, `texts`, `analyse`, `_find_forensic`, `main`
- `scripts/new_test.py`: `_acceptance_dir`, `_slug`, `test_id`, `test_filename`, `allocate`, `_stub`, `main`
- `scripts/pin_authoring_lint.py`: `main`
- `scripts/pin_lanes.py`: `main`
- `scripts/preship_gate.py`: `_run`, `_git`, `_load_config`, `_changed_files`, `_diff_text`, `main`
- `scripts/seed_teams.py`: `_load_runbooks`, `_agent_index`, `_frontmatter`, `_pick_runbooks`, `_roster_slugs`, `seed`, `seed.name_of`, `seed.ensure`, `main`
- `scripts/tb-screen.sh`
- `scripts/train_tier_shadow.py`: `build_examples`, `split`, `_jsonl`, `main`, `main.predict`
- `scripts/hooks/guard_git.py`: `_run_git`, `_norm`, `_unresolvable`, `_target_from_flag`, `_resolve_target`, `_toplevel`, `_main_worktree`, `_linked_worktrees`, `_block`, `_truthy`, `_cmd_start`, `_git_ops`, `_is_linked`, `_merge_head_exists`, `_configured_merge_branch`, `_on_merge_branch`, `_rest_after`, `_shell_read_only`, `_sanctioned_door`, `_sanctioned_door._is_delete`, `_decide_op`, `_guard_git`, `_guard_shell`, `_python_command_strings`, `_python_command_strings._const`, `_guard_python`, `main`

**src/longrun/__init__.py** (1 files, 2 symbols):

- `src/longrun/__init__.py`: `_version_from_describe`, `_derive_version`

**src/longrun/agent** (16 files, 600 symbols):

- `src/longrun/agent/__init__.py`
- `src/longrun/agent/acceptance.py`: `normalize`, `_shell_calls`, `_write_calls`, `check_predicates`, `all_hold`
- `src/longrun/agent/agency.py`: `agency_dir`, `available`, `agent_index`, `frontmatter`, `_body`, `role_body`, `by_name`, `role_for`, `fill_roles`
- `src/longrun/agent/agent.py`: `system_prompt`, `rules_context`, `matrix_context`, `self_summary`, `self_knowledge`, `context_summary`, `_repair_misplaced_tool_name`, `_name_parse_stop`, `_json_break`, `_cut_mark`, `_rejected_reply_note`, `_after_invalid_reply`, `invalid_reply_cap`, `invalid_reply_cap._at_least_one`, `blocked_repeat_cap`, `blocked_repeat_cap._at_least_one`, `conversation_health_mode`, `conversation_health_report`, `repeat_success_cap`, `repeat_success_cap._at_least_one`, `repeat_progress_window`, `repeat_progress_window._at_least_one`, `repeat_probe_progress`, `repeat_probe_progress._at_least_one`, `repeat_readonly_tools`, `repeat_receipt_tools`, `repeat_mint_tools`, `_is_mint_tool`, `failed_repeat_cap`, `failed_repeat_cap._at_least_one`, `failure_signature`, `_autodebug_clean`, `_register_autodebug_crossing`, `_register_failed_repeat_autodebug`, `register_unreported_failures`, `_register_repeat_autodebug`, `_register_read_loop_autodebug`, `inject_repeat_decision`, `inject_identical_cap`, `_phase`, `_prose_recovery_note`, `_goal_pin_text`, `_goal_block`, `_document_block`, `_reference_block`, `state_block`, `start_run_graph`, `finish_run_graph`, `graph_post`, `_steer_sender`, `harness_wrap`, `_pivot_decide`, `_pivot_sync_text`, `_next_stale`, `_looks_like_dsml`, `_dsml_coerce`, `_dsml_unwrap_args`, `_json_prefix`, `_looks_like_tool_markup`, `_tool_call_envelope_body`, `_known_tool_name`, `_decode_wire_tool`, `_argkv_action`, `looks_like_json_action`, `_looks_like_action_dict`, `_tool_near_misses`, `_tool_by_args_and_name`, `_args_of_which_tool`, `_invalid_action_note`, `_empty_schema`, `_empty_required`, `_empty_alternatives`, `_empty_template`, `_offer_native_schema`, `_empty_call_note`, `_empty_missing_names`, `_looks_like_promise`, `_advance_tool_failure_streak`, `_skill_hints`, `_is_not_found_result`, `_not_found_note`, `_is_nonretryable_result`, `_refused_note`, `_stuck_note`, `_repeat_block_note`, `_obs_identity`, `_read_content_lines`, `_norm_path_key`, `_read_overlap_frac`, `_mutated_path_keys`, `_repeat_success_block_note`, `_read_resume_call`, `_repeat_cached_note`, `_repeat_receipt_note`, `_repeat_mint_note`, `_repeat_warn_note`, `_repeat_record`, `_repeat_fail_warn_note`, `_repeat_fail_record`, `_drain_inbound`, `_plan_only_refusal`, `_open_plan_steps`, `_open_todo_brief`, `_next_open_todo`, `_next_open_line`, `_independent_open_nodes`, `_session_has_exclusive`, `_fanout_text`, `_plan_first_text`, `_nudge_open_todos`, `_close_todos_text`, `_failed_delegation_gate`, `_failed_delegation_text`, `_goal_resend_tail`, `_goal_unverified_nudge`, `_no_progress_recovery_text`, `_goal_recovery_nudge`, `_clean_offload`, `_readable_offload_text`, `offload_observation`, `_fit_batch_observations`, `_chat_tool_call`, `_chat_tool_call._wire`, `_card_tool_name`, `_effect_trace`, `_card_args`, `apply_chat_todos`, `_resolve_graph_node`, `_missing_step_hint`, `_apply_chat_todo_updates`, `_apply_chat_todo_updates._render_line`, `_apply_chat_replan`, `_exc_text`, `_lane_failure`, `_apply_chat_subagent`, `_direct_reports_hint`, `_apply_chat_dispatch`, `_dispatch_detached`, `_apply_chat_goal_action`, `_apply_chat_goal_action._pick`, `_apply_chat_goal_action._fail`, `_apply_chat_goal_action._pursue`, `_runtime_int`, `parallel_tool_cap`, `batch_items`, `_human_ask_args`, `_is_human_item`, `_batch_without_human`, `_is_dispatch_item`, `_dispatch_key`, `_dispatch_wait`, `_split_batch_items`, `_runs_in_shared_terminal`, `_is_vision_tool_item`, `map_tools`, `_note_chat_mutation`, `_shell_looks_read_only`, `_note_chat_verification`, `_claim_step`, `_batch_record_read`, `_apply_chat_batch`, `_apply_chat_batch._say_for`, `_apply_chat_batch._say_for_sub`, `_apply_chat_batch._say_sub_card`, `_apply_chat_batch._one_tool`, `_apply_chat_batch._sj_hook`, `_tool_evidence`, `maybe_reflect`, `_is_correction`, `_correction_tokens`, `_correction_similar`, `_note_correction`, `_third_correction_note`, `_turn_importance`, `_gate_observation`, `_improvement_pass`, `apply_skill_slash`, `apply_skill_slash._resolve`, `apply_skill_slash._resolve._miss`, `_extract_image_paths`, `_image_content_blocks`, `_vision_surrogate`, `_vision_surrogate._done`, `_surrogate_with_reason`, `_vision_notice`, `_reasoning_retry_notice`, `_vision_delivery`, `_inject_vision_blocks`, `_attach_tool_vision`, `_last_user_text`, `user_turn_context`, `assemble_turn`, `publish_system_prompt`, `system_fingerprint`, `rules_fingerprint_changed`, `_abort_label`, `model_fallback_notice`, `_sync_compacted_turn`, `_harness_action_alias`, `_harness_action_openai`, `_term_action`, `_is_explicit_finish`, `_request_thread`, `_with_known_gaps`, `_closure_check_prompt`, `_forced_close_verify_text`, `_goal_closure_prompt`, `_goal_rec_objective`, `_failed_call_check_prompt`, `_failure_contract_text`, `_goal_already_closed`, `_turn_verify_text`, `_mid_work_close_text`, `_turn_verify_verdict`, `_blocked_stop`, `_turn_verify_bounce`, `_turn_unfinished`, `_finish_gated`, `_harness_state_roots`, `_other_session_roots`, `_stop_floor_text`, `_record_delegated`, `_delegated_review_text`, `_midturn_compact_ineffective`, `_midturn_compact`, `_turn_effort`, `_review_for_effort`, `_readback_since`, `_readback_since._is_cont`, `_deliverable_review_text`, `_citation_gate_text`, `_review_action_owed`, `_verify_gate_text`, `_needs_evidence`, `_prior_task_evidence`, `_evidence_gate_text`, `_claims_action`, `_action_gate_text`, `_narrates_intent`, `_intent_gate_text`, `_visible_reply`, `_reply_prose_before_call`, `_answer_from_reply`, `_model_call_timeout`, `_is_timeout_err`, `_reasoning_only_action`, `normalize_action`, `_dsml_attr_value`, `_dsml_body_attrs`, `_dsml_one_invoke`, `_dsml_action`, `_tool_markup_action`, `_tagged_action`, `extract_action`, `_step_is_action`, `_native_tool_schemas`, `_turn_flags`, `_emit_final_reply`, `chat_once`, `chat_once._record_usage`, `chat_once._emit_context`, `chat_once._diff_signals`, `chat_once._cur_node`, `chat_once.on_event`, `chat_once._after`, `chat_once._durable_flush`, `chat_once._on_failover`, `chat_once._note_fallback`, `chat_once._inject`, `chat_once._withdraw`, `chat_once._goal_close_round`, `chat_once._trim_midturn`, `chat_once._trim_midturn._used`, `chat_once._guard_window`, `chat_once._capture`, `chat_once._cap_final`, `chat_once._as_record`, `generate_plan`, `_doc_completion`, `generate_plan_doc`, `generate_spec_docs`, `apply_agent_action`, `_mirror_graph`, `_agent_history`, `agent_run`, `agent_run._llm`, `_server`
- `src/longrun/agent/agents.py`: `pin_code`, `_load`, `_save`, `_free_number`, `AgentRegistry`, `AgentRegistry.list`, `AgentRegistry.teams_for`, `AgentRegistry.agents_of_team`, `AgentRegistry.get`, `AgentRegistry.is_agent`, `AgentRegistry.resolve`, `AgentRegistry.by_id`, `AgentRegistry._find`, `AgentRegistry._reaches`, `AgentRegistry.chain_of_command`, `AgentRegistry._subtree`, `AgentRegistry.reports_of`, `AgentRegistry.is_top`, `AgentRegistry.is_team_top`, `AgentRegistry.team_of`, `AgentRegistry.subtree`, `AgentRegistry.can_manage`, `AgentRegistry.team_tree`, `AgentRegistry.name_taken`, `AgentRegistry.charge`, `AgentRegistry.designate`, `AgentRegistry.sync_title`, `AgentRegistry.set_name`, `AgentRegistry.set_model`, `AgentRegistry.set_workspace`, `AgentRegistry._resolve`, `AgentRegistry.note_team_memberships`, `AgentRegistry.note_team_membership`, `AgentRegistry.release`, `AgentRegistry.reconcile`, `AgentRegistry.tree`, `AgentRegistry.guards`, `missing_refs`
- `src/longrun/agent/architect.py`: `choose_team_symbol`, `is_exclusive_name`, `is_system_session`, `is_architect_session`, `_legacy_value`, `_legacy_obj`, `_legacy_rename`, `_legacy_rewrite_json`, `_legacy_events`, `_legacy_access_flag`, `_legacy_access_flags`, `migrate_legacy_identity`, `_ensure_resident_record`, `_ensure_pinned_agent`, `ensure_system_session`, `ensure_telegram_session`, `ensure_janitor_session`, `_sync_janitor_agent_name`, `ensure_resident_sessions`, `is_undeletable`, `reset_stateless_session`, `_is_top_leader`, `access_from_record`, `effective_access_map`, `privileged_sessions`, `authority_root`, `session_has_access`, `set_session_access`, `access_class`, `exclusive_default_approval`, `check_dual_permission`, `check_delegation`, `coordinator_scope`, `job_scope`, `_scope_denied`, `can_delegate`, `delegation_section`, `_caller_agent_id`, `_job_in_scope`, `pick_cheap_remote_model`, `resolve_automation_model`, `_resolve_agent_session`, `agent_ref_error`, `resolve_agent_session`, `_resolve_session_strict`, `_ensure_agent_workspace`, `_agent_create`, `_agent_update`, `_agent_get`, `_not_found`, `_agent_list`, `_remove_workspace_path`, `_workspace_removal`, `_agent_delete`, `_agent_prompt_set`, `_agent_prompt_get`, `_agent_prompt_clear`, `_team_get`, `_team_list`, `_team_update`, `_team_delete`, `_team_member_add`, `_team_member_remove`, `_team_membership`, `_team_models_set`, `_placeholder_aim_reason`, `_open_job_cap`, `_open_jobs_for`, `_consume_session_create_budget`, `_job_create`, `_job_update`, `_job_comment`, `_job_wake`, `_job_dispatch`, `_job_get`, `_job_read`, `_job_wait`, `_job_wait._run_line`, `_child_durable_state`, `_delegate_status`, `_job_list`, `_job_delete`, `_routine_create`, `_routine_update`, `_routine_get`, `_routine_list`, `_routine_delete`, `_session_create`, `_session_rename`, `_session_delete_preview`, `_session_delete`, `_session_delete._delete_one`, `_session_model_set`, `_team_create`, `_webui_inspect`, `_teamorg_snapshot`, `_teamorg_snapshot._pack`, `_teamorg_snapshot._size`, `_contains_forbidden_safety_key`, `_contains_forbidden_safety_text`, `_webui_configure`, `_webui_providers`, `_webui_skills_remove`, `_webui_mcp`, `_webui_knowledge`, `execute`, `automate`
- `src/longrun/agent/automation_log.py`: `mutating_tools`, `_target`, `_chars`, `_ok_of`, `_calls_of`, `writes_from_trace`, `_read_lines`, `_compact`, `record`, `_append`, `_parse`, `_runs`, `read_runs`, `last_write_by_target`, `clear`
- `src/longrun/agent/bridge.py`: `_orbit_module`, `orbit_page`, `orbit_handle`
- `src/longrun/agent/editorctx.py`: `_mtime`, `_read_file`, `cfg`, `_now`, `_line_of`, `normalize`, `put`, `get`, `clear`, `describe`, `_longest_fence`, `block`, `_reset_for_tests`
- `src/longrun/agent/prompts.py`
- `src/longrun/agent/reuse_hygiene.py`: `_tokens`, `recorded_overrides`, `_is_mail`, `_read_state`, `_recent_text`, `_same_topic`, `check_reuse`
- `src/longrun/agent/role_seeds.py`: `seed_path`, `seed_body`, `seed_for_session`, `seed_session_role`, `missing_seed_sessions`, `orphan_seed_sessions`, `missing_seed_issues`, `seed_resident_roles`
- `src/longrun/agent/session_jobs.py`: `_safe`, `path_for`, `_empty`, `_load`, `_save`, `_publish`, `_normalise`, `create`, `_gm_flag`, `goal_mode_flag`, `_steps`, `_input_block`, `run`, `_pick`, `_depth`, `_worker_cap`, `describe`, `_rel`, `_render_text`, `delete`
- `src/longrun/agent/subagent.py`: `_report_subagents`, `overlay_path`, `_overlay_path`, `_read_doc`, `_deep_merge`, `_diff_overlay`, `_mtime`, `load_cfg`, `_load_cfg_for_scope`, `save_cfg`, `default_steps`, `_role_spec`, `role_brief`, `role_trigger`, `role_tools`, `_expand_allow`, `bind_authority`, `merge_roles`, `running_count`, `_safe`, `rec_path`, `_persist`, `load_record`, `exists`, `reconcile_orphans`, `purge_parent`, `_dirty_worktree_note`, `_verdict`, `_trace_slice`, `_history_slice`, `goal_mode_flag`, `_goal_verdict`, `_goal_verdict._as_int`, `_goal_loop`, `_trace_steps`, `_goal_loop_body`, `_shrink`, `new_id`, `depth_of`, `depth_allowed`, `spawn`, `spawn._tagged`, `spawn._run`, `resume`, `_resumable`, `_resume_record`, `_resume_record._do_resume`, `_resume_record._release_when_done`, `resume_parked`, `resume_parked._sweep_bg`, `_repair_once`, `collect`, `control`, `steer`, `authority_parent`, `children_of`, `status`, `_publish_event`, `observation_formatter`
- `src/longrun/agent/swarm.py`: `_ensure_file`, `_load`, `_save`, `post`, `clear`, `delete`, `get`, `search`, `thread`, `stats`, `_notify`, `watch_gen`, `Coordinator`, `Coordinator.__init__`, `Coordinator.decompose_goal`, `Coordinator.run_swarm`, `init`
- `src/longrun/agent/trace_policy.py`: `_to_budget`, `_base_path`, `_overlay_path`, `_stat_key`, `_read_doc`, `_apply`, `load`, `count_required_executed`, `unknown_subagent_ids`, `escalate`, `intent_note`, `intent_note_for_action`

**src/longrun/core** (50 files, 1802 symbols):

- `src/longrun/core/__init__.py`
- `src/longrun/core/api_v02.py`: `_srv`, `_publish`, `AbortRun`, `normalize_tool_args`, `SessionScopeResolutionError`, `session_scope`, `RunState`, `RunState.__init__`, `RunState.public`, `new_run`, `run_get`, `run_control`, `run_inbox_depth`, `run_inbox_id`, `push_run_steer`, `run_steer`, `_steer_head`, `_drain_run_inbox`, `abort_all_runs`, `_session_stopped`, `cancel_of`, `ParkRun`, `checkpoint`, `_trace_policy_escalation`, `_trace_escalation`, `_canonical_trace`, `_effect_escalation`, `_recovery_target`, `_recovery_evidence`, `_recovery_readback`, `_recovery_capabilities`, `_recovery_escalation`, `_intent_audit`, `_strong_tokens`, `_remember_untrusted`, `_forget_untrusted`, `_untrusted_memory`, `_memory_gate`, `_workspace_is_object_field`, `_inject_workspace`, `tool_action`, `_run_observation`, `batch_action`, `batch_action._is_tool`, `batch_action._one_tool`, `gated_call`, `_gated_call_impl`, `tool_context`, `_routed_agent_model`, `agent_model_for`, `_ToolFreq`, `_ToolFreq.__init__`, `_ToolFreq.from_config`, `_ToolFreq._limits`, `_ToolFreq.observe`, `_to_pos_int`, `_action_tool_names`, `_account_call`, `_run_tree_spent`, `_effective_budget`, `_budget_exceeded`, `remaining_run_budget`, `child_run_budget`, `_effective_usd_budget`, `_usd_warn_pct`, `usd_gate`, `usd_budget_message`, `acceptance_spec`, `run_acceptance`, `agent_run_v2`, `agent_run_v2._preserve_last_state`, `agent_run_v2._record_metrics`, `failed_tool_calls`, `run_evidence`, `finish_summary`, `max_steps_summary`, `_result`, `_goal_title`, `_transient_model_error`, `agent_stream_gen_v2`, `agent_stream_gen_v2.on_event`, `agent_stream_gen_v2.worker`, `LocalApi`, `LocalApi.status`, `LocalApi.chat`, `LocalApi.plan`, `LocalApi.tasks`, `LocalApi.agent_run`, `LocalApi.feed`, `LocalApi.tools`, `LocalApi.approvals`, `_lazy`, `_r`, `_goal_action`, `handle`, `handle._index_progress`, `_sse`, `_mcp_message`, `_reload_policy`, `update_policy`, `_apply_tool_fields`, `_policy_refusal`, `_update_policy`, `provider_upsert`, `provider_remove`, `provider_add_model`, `provider_remove_model`, `provider_set_default`, `provider_reload`, `provider_test`, `model_test`, `_browse_roots`, `_path_is_within`, `fs_dirs`, `_ws_root`, `_session_workspace_roots`, `_fs_allowed_roots`, `_strip_file_url`, `_resolve_fs_arg`, `_safe_fs_path`, `_link_roots`, `_link_roots.add`, `_find_by_tail`, `_find_by_basename`, `_link_path`, `_link_path._ok`, `fs_resolve`, `_fs_deny`, `fs_list`, `fs_find`, `fs_read`, `_struct_scalar`, `_struct_node`, `fs_structured`, `_sheet_cell`, `fs_sheet`, `_slide_rgb`, `_slide_align`, `_slide_fill`, `_slide_paras`, `_slide_shape`, `fs_slides`, `_fs_raw`, `_journal_save`, `fs_write`, `fs_mkdir`, `attach_save`, `_term`, `term_exec`, `term_list`, `term_poll`, `term_reset`, `edits_summary`, `edits_diff`, `edits_undo`, `edits_approve`, `_git_target`, `git_repos`, `_git_scope`, `git_status`, `git_diff`, `git_compare`, `git_compare_ai`, `git_live`, `git_live_save`, `git_review`, `git_review_ai`, `_git_log_cfg`, `_git_log_cached`, `_git_log_done`, `git_log`, `_git_log_impl`, `git_stage`, `git_discard`, `git_commit`, `git_amend`, `git_switch`, `git_worktree`, `git_branch`, `git_fork`, `git_tag`, `git_cherry_pick`, `git_revert`, `git_reset`, `git_history`, `git_history_abort`, `git_branches`, `git_tags`, `git_fetch`, `git_pull`, `git_push`, `git_sync`, `artifacts_list`, `artifact_file_response`, `_session_ws`, `_chat_obs_full`, `counterfactual_run`, `counterfactual_chain_run`, `model_counterfactual_run`, `_codebase_hint`, `_watcher_is_current`, `codebase_status`, `codebase_files`, `codebase_search`, `knowledge_status`, `knowledge_notebooks`, `knowledge_sources`, `knowledge_files`, `knowledge_search`, `knowledge_read`, `knowledge_notebook_action`, `knowledge_source_action`, `index_config_get`, `rules_status`, `rules_save`, `workspace_get`, `workspace_set`, `install_skill_raw`
- `src/longrun/core/artifacts.py`: `artifacts_dir`, `declared_roots`, `_artifact_id`, `content_type`, `kind_of`, `_index_path`, `_read_index`, `_write_index`, `_row`, `list_artifacts`, `register_artifact`, `resolve_artifact`
- `src/longrun/core/capabilities.py`: `_connectors_line`, `_mcp_line`, `_scheduler_line`, `_vault_line`, `_devices_line`, `context_block`
- `src/longrun/core/chat_starts.py`: `mark_live`, `is_live`, `finish`, `fingerprint`, `_table`, `lookup`, `reserve`, `set_status`
- `src/longrun/core/commands.py`: `_reserved`, `path`, `_read_raw`, `_clean`, `list_commands`, `get`, `validate`, `_write`, `upsert`, `remove`
- `src/longrun/core/configfiles.py`: `_path`, `list_files`, `read_file`, `overlay_name`, `_overlay_path`, `_flatten`, `_unwrap_root`, `_identities`, `_effective_rows`, `effective_file`, `_read_text`, `_backup`, `_yaml_parse`, `write_file`, `refresh`, `refresh.attempt`
- `src/longrun/core/connectors.py`: `_set_keys`, `_declared_scopes`, `available`, `install`, `test`
- `src/longrun/core/context_breakdown.py`: `_url_key`, `_sort_key`, `sort_items`, `sort_breakdown`, `attribute_items`, `attribute_items._add`, `attribute_items._canon`, `enrich_categories`, `line_carve_tokens`, `reconcile_categories`, `format_summary`
- `src/longrun/core/deck_views.py`: `_empty`, `_clean_view`, `_normalise`, `get`, `save`, `handle`
- `src/longrun/core/diagnostics.py`: `_safe_label`, `_safe_ref`, `_safe_session`, `_issue`, `validate_config_sources`, `_setting_reason`, `validate_setting_values`, `_self_argv`, `token_on_cmdline`, `auth_issues`, `_models`, `_provider_for_ref`, `validate_provider_config`, `validate_provider_config.check_ref`, `run_checks`, `_unknown_tunable_issues`, `_config_sources`, `_read_yaml`, `_raw_routing`, `_structured_setting_issues`, `backup_issues`, `overlay_issues`, `governance_issues`, `guardrails_issues`, `_dur_label`, `_newest_source`, `service_freshness_issues`, `_worktree_idle_age_days`, `_age_label`, `worktree_issues`, `trunk_dirty_issues`, `_is_main_checkout`, `mcp_issues`, `knowledge_issues`, `sandbox_issues`, `summarize`, `first_seen`, `_explain`, `compaction_metrics`, `_error_body_text`, `_body_excerpt`, `classify_model_error`, `_scrub`, `_auto_cfg`, `_auto_enabled`, `_auto_queue`, `pending_notes`, `_diag_runtime`, `collect_bounded`, `collect_bounded._work`, `run_cadence`, `note_from_issue`, `queue_active_issue_notes`, `drain_auto_notes`, `reset_auto_notes`, `record_failure`, `report_model_failure`, `_dedupe`, `_scheduler_metrics`, `_doc_review_metrics`, `doc_review_state`, `doc_review_issues`, `resident_seed_issues`, `collect`, `collect._authentication`, `collect._configuration`, `collect._models`, `collect._channels`
- `src/longrun/core/diagnostics_remediation.py`: `_cfg`, `_state_path`, `_read_state`, `_write_state`, `_ledger`, `_publish`, `_collect`, `_entry`, `_attempts_in_window`, `annotate`, `_act_restart`, `_act_sweep`, `_act_restore_trunk`, `_verify_immediate`, `_pick`, `check_once`, `_env_disabled`, `_watch_loop`, `start_async`, `stop_diagnostics_remediation`
- `src/longrun/core/docreview.py`: `docs_overlay_path`, `raw_config`, `_docs_doc`, `_yaml_cfg`, `load_config`, `register_path`, `read_register`, `make_entry`, `append_entry`, `git`, `head_commit`, `commits_map`, `stamp_of`, `read_text`, `collect`, `status`, `stamp_set`, `_decl_end_at`, `_scan_decl`, `_prolog_end`, `_find_decl`, `_may_carry_decl`, `_stamp_after_prolog`, `_write_atomic`
- `src/longrun/core/events.py`: `_connect_events`, `db`, `prune_events`, `retention_floor`, `truncate`, `start_event_pruning`, `start_event_pruning.loop`, `stop_event_pruning`, `_cfg_watch_files`, `start_config_watch`, `start_config_watch.loop`, `stop_config_watch`, `_stale_turn_secs`, `_belongs_to_turn`, `_sweep_stale_locked`, `_emit_stalled`, `_sweep_stale`, `feed_seq`, `_turn_lock`, `turn_active`, `session_active`, `_pid_alive`, `active_sessions`, `owns_turn`, `turn_lock`, `forget_session_runtime`, `register_active`, `active_info`, `active_snapshot`, `add_sse_queue`, `discard_sse_queue`, `bind_run`, `run_session`, `set_turn_event_context`, `turn_event_session`, `add_listener`, `remove_listener`, `publish`, `turn_begin`, `turn_end`, `_release_doing_todos`, `set_turn_sink`, `turn_sink`, `events_since`, `events_page`, `replay_page`, `query_events`, `_as_pos_int`, `event_by_id`, `lineage`
- `src/longrun/core/evolution.py`: `_defaults`, `_cfg_self`, `_cfg`, `_enabled_self`, `enabled`, `_active`, `_sess_of`, `self_target`, `_slug`, `_git_toplevel`, `_workspace_dir`, `resolve_target`, `_target_ctx`, `_targeted`, `_targeted._w`, `repo_root`, `_git_env`, `_git`, `WorktreeWriterBusy`, `_abs_git_dir`, `_lock_path`, `_flock_exclusive`, `_flock_release`, `evo_lock`, `_proc_available`, `_proc_writer_scan`, `_proc_scan_complete`, `_live_git_writers`, `_lock_identity`, `_stale_index_lock`, `_wt_wait_seconds`, `_wt_busy_message`, `_explain_index_lock`, `_wt_name_from_call`, `_wt_serialised`, `_wt_serialised._w`, `worktree_write_lock`, `_wt_busy_result`, `_held_locks`, `_serialised`, `_serialised._wrapped`, `_head_sha`, `verify_merge_result`, `_current_branch`, `_is_clean`, `_branch_exists`, `_paused_merge_rows`, `_tag_exists`, `_stamp`, `_free_restore_tag`, `_valid_name`, `_worktree_path`, `restore_points`, `prepare`, `status`, `_experiments_raw`, `_worktree_map`, `same_tree`, `is_ancestor`, `commits_ahead`, `worktree_dirty_paths`, `_unmerged`, `_in_progress`, `_conflict_markers`, `_pending`, `_own_range`, `_branch_files`, `_change_size`, `overlaps`, `plan`, `plan.find`, `list_experiments`, `git_problems`, `create`, `diff`, `commit`, `_evo_diff_lines`, `_evo_review_prompt`, `classify_severity`, `review`, `review_selection`, `abandon`, `classify_merge_failure`, `_name_status`, `_removed_lines`, `_added_defs`, `merge_loss_risk`, `_ruff_bin`, `undefined_names`, `undefined_names._names`, `_badge_files_tracked`, `_arch_files_tracked`, `_arch_generated_paths`, `_arch_conflict_regenerable`, `_run_arch_sync`, `_arch_staged_now`, `_drop_arch_refresh`, `_stamp_normalised`, `_arch_staged_stamp_only`, `_arch_stamp_only_worktree`, `_arch_stamp_lag`, `_run_badge_sync`, `merge`, `_tag_merged`, `rebase`, `continue_op`, `abort_op`, `restore_trunk`, `rollback`, `_refused`, `state_dir`, `boot_failure`, `ack_boot_failure`, `boot_failure_block`, `_operator_note`, `prompt_section_text`
- `src/longrun/core/forge.py`: `_q`, `req`, `_state_path`, `_current_session`, `_set_current_session`, `_clear_current_session`, `_chat_ref`, `_no_current_session`, `sse`, `_brief`, `stream_chat`, `cmd_chat`, `cmd_agent`, `cmd_plan`, `cmd_tasks`, `_route`, `_path`, `cmd_status`, `cmd_worktrees`, `cmd_health`, `cmd_threads`, `cmd_architect`, `cmd_telegram`, `cmd_sandbox`, `cmd_tools`, `cmd_approvals`, `cmd_runs`, `cmd_control`, `cmd_memory`, `_load_doc`, `_emit`, `cmd_graph`, `cmd_refcheck`, `cmd_progressguard`, `cmd_nums`, `cmd_silentedit`, `cmd_ruleport`, `cmd_dreaming`, `cmd_promptaudit`, `_autodebug_cfg`, `_autodebug_graduated`, `_autodebug_session_counts`, `_autodebug_run_pins`, `_autodebug_reverify`, `_autodebug_reverify._flag`, `cmd_autodebug`, `_pin_resolve`, `_pin_run`, `_cmd_pins`, `cmd_pins`, `_metrics_cfg`, `metrics_sources`, `cmd_metrics`, `cmd_harnesscov`, `cmd_harnessaudit`, `cmd_modelbudget`, `cmd_docsguard`, `cmd_regret`, `cmd_compensation`, `cmd_mustsay`, `cmd_preset`, `cmd_carry`, `cmd_episodes`, `cmd_contract`, `cmd_recovery`, `cmd_effects`, `_context_cost`, `cmd_commit`, `cmd_expectations`, `cmd_governance`, `cmd_capsule`, `cmd_flow`, `cmd_selfdirected`, `cmd_harnessevo`, `cmd_constraintcompliance`, `cmd_contextpipeline`, `cmd_stepzero`, `cmd_harnessrecord`, `cmd_conduct`, `cmd_completion`, `cmd_skillret`, `cmd_ruleret`, `cmd_skillquality`, `cmd_opspolicy`, `cmd_execpolicy`, `cmd_skilladapter`, `cmd_intake`, `cmd_memcredit`, `cmd_lessongate`, `cmd_seclattice`, `cmd_optmemory`, `cmd_detour`, `cmd_patchprobe`, `cmd_poison`, `cmd_boundary`, `cmd_gapleak`, `cmd_binding`, `cmd_gateway`, `cmd_scoring`, `cmd_reversibility`, `cmd_gain`, `cmd_history`, `cmd_composed`, `cmd_measure`, `cmd_trap`, `cmd_evidence`, `cmd_stress`, `cmd_trial`, `cmd_scope`, `cmd_round`, `cmd_attest`, `cmd_criteria`, `cmd_rubric`, `cmd_docmaint`, `cmd_priority`, `cmd_values`, `cmd_crossenv`, `cmd_resolution`, `cmd_replay`, `cmd_determinism`, `cmd_latency_budget`, `cmd_evolution_efficacy`, `cmd_adaptation`, `cmd_otlp_export`, `cmd_agent_plugins`, `cmd_speculation`, `cmd_mcp_server_card`, `cmd_agent_identity`, `cmd_prefix_stability`, `cmd_memory_promotion`, `cmd_regression_case`, `cmd_token_efficiency`, `cmd_feedback_compute`, `cmd_state_check`, `cmd_harness_contract`, `cmd_deviation_disclosure`, `cmd_observation_continuity`, `cmd_inter_agent_security`, `cmd_compaction_tail_budget`, `cmd_tool_definition_drift`, `cmd_dialogue`, `cmd_selective`, `cmd_continuation`, `cmd_hazard`, `cmd_guidelines`, `cmd_verified`, `cmd_cascade`, `cmd_compaction`, `cmd_workreport`, `cmd_effectstate`, `cmd_skillos`, `cmd_greprecall`, `cmd_bench`, `cmd_deliberation`, `cmd_frontier`, `cmd_transfer`, `cmd_repair`, `cmd_validation`, `cmd_grounding`, `cmd_folding`, `cmd_invocation`, `cmd_capabilities`, `cmd_govern`, `cmd_typed`, `cmd_pipeline`, `cmd_envelope`, `cmd_tracefp`, `cmd_modelhandoff`, `cmd_admission`, `cmd_statesched`, `cmd_capacity`, `cmd_slots`, `cmd_privmem`, `cmd_privaudit`, `cmd_updategate`, `cmd_expledger`, `cmd_prefetch`, `cmd_coverage`, `cmd_purpleloop`, `cmd_renderdef`, `cmd_stateev`, `cmd_evidenceview`, `cmd_uncert`, `cmd_skillcfi`, `cmd_memcomm`, `cmd_sparseval`, `cmd_budgetaudit`, `cmd_simaudit`, `cmd_progjudge`, `cmd_reql`, `cmd_replan`, `cmd_localcost`, `cmd_intentc`, `cmd_warrant`, `cmd_platformeval`, `cmd_contaudit`, `cmd_toolext`, `cmd_fastpath`, `cmd_tariff`, `cmd_hyperke`, `cmd_beliefprobe`, `cmd_awareness`, `cmd_diagtaxonomy`, `cmd_orchcredit`, `_schema_record`, `_live_call`, `cmd_intentgraph`, `cmd_writeguard`, `cmd_ctxregime`, `cmd_skillgate`, `cmd_skillflow`, `cmd_skilleve`, `cmd_takeover`, `cmd_anytime`, `cmd_longhorizon`, `cmd_memchannel`, `cmd_memauthority`, `cmd_exfild`, `cmd_formation`, `cmd_teammate`, `cmd_evalsbaseline`, `cmd_goldenanswers`, `cmd_museprincipals`, `cmd_instructions`, `cmd_teamsafety`, `cmd_toolgraph`, `cmd_subagent`, `cmd_meta`, `cmd_blackboard`, `cmd_acp`, `cmd_swarm`, `cmd_mcp`, `cmd_market`, `cmd_market._age`, `cmd_models`, `cmd_index`, `cmd_knowledge`, `cmd_research`, `cmd_embedding`, `cmd_feed`, `_print_history_full`, `cmd_sessions`, `cmd_docs`, `cmd_context`, `cmd_hooks`, `cmd_routing`, `cmd_setup`, `cmd_skills`, `cmd_autonomy`, `cmd_reuse`, `cmd_principals`, `cmd_residency`, `cmd_optimizerruns`, `cmd_procedure`, `cmd_intent`, `cmd_handoff`, `cmd_invariants`, `cmd_manifest`, `cmd_checkpoints`, `cmd_self`, `cmd_selfcheck`, `cmd_providers`, `cmd_eval`, `cmd_voice`, `cmd_events`, `_agent_row`, `_resolve_session`, `cmd_roles`, `cmd_rules`, `cmd_goal`, `cmd_costs`, `cmd_artifacts`, `cmd_git`, `cmd_workspace`, `cmd_fs`, `cmd_improve`, `cmd_edits`, `cmd_diagnostics`, `cmd_agents`, `cmd_routines`, `cmd_webhooks`, `cmd_teams`, `cmd_jobs`, `cmd_paperclip_bot`, `cmd_harness`, `_build_parser`, `main`
- `src/longrun/core/git_analysis.py`: `_as_int`, `_live_file`, `_run_when`, `_tombstone_list`, `_merge_tombstones`, `_drop_tombstoned_head`, `live_save`, `live_load`, `live_clear`, `_live_mutate_runs`, `live_delete_run`, `live_delete_run.fn`, `live_clear_failed_runs`, `live_clear_failed_runs.fn`, `as_messages`, `messages_block`, `extract_json`, `findings_from_json`, `parse_ai_review`, `ask_reviewer`, `parse_ai_orient`, `orient_from_json`, `compare_prompt`
- `src/longrun/core/harness_attach.py`: `normalize_harness_path`, `_run_probe`, `probe_harness`
- `src/longrun/core/health.py`: `HealthBoard`, `HealthBoard.__init__`, `HealthBoard.claim`, `HealthBoard.report`, `HealthBoard.snapshot`, `HealthBoard.reset`, `_probe`, `_scheduler_probe`, `_events_probe`, `_memory_probe`, `_approvals_probe`, `_router_probe`, `_sandbox_probe`, `_webhooks_probe`, `_runtime_secs`, `collect`
- `src/longrun/core/homemove.py`: `status`, `_set`, `_walk`, `validate`, `_copy_tree`, `_merge_move`, `_run`, `_run._on_bytes`, `_publish`, `start`, `restart_supervised`
- `src/longrun/core/httpapi.py`: `client_gone`, `watch_client`, `_read_bounded_body`, `_planner_model`, `_open_session`, `_same_secret`, `check_auth`, `boot_url`, `first_run_setup_available`, `shell_build`, `shell_version`, `lan_bind_allowed`, `configure_first_run_token`, `sync_runtime_token`, `_as_int`, `_bad_session_id`, `_boot_diagnostics_background`, `_boot_diagnostics_background._warm`, `_boot_readcache_background`, `_boot_readcache_background._warm`, `_sessions_page`, `_int_arg`, `_history_window`, `_chat_failure_issue`, `_goal_objective`, `_goal_mode_of`, `goal_verified`, `_goal_begin`, `_goal_end`, `_stamp_goal_verdict`, `_redeliver_stranded_steers`, `_continue_goal_after_turn`, `continue_goal_after_turn`, `_resume_message`, `start_goal_turn`, `continue_remains_after_turn`, `_reconcile_remains_failures`, `_is_remains_continuation`, `_session_is_probe`, `_DiscardTurnFrames`, `_DiscardTurnFrames.put`, `parent_bridge`, `parent_bridge._emit`, `_draining`, `_start_chat_worker`, `_start_chat_worker._delta`, `_start_chat_worker.on_delta`, `_start_chat_worker.worker`, `_start_chat_worker.worker._emit`, `_start_chat_worker.finish_stream`, `start_session_turn`, `chat_stream_gen`, `_attach_frame`, `chat_attach_gen`, `feed_gen`, `_BoundedFeedQueue`, `_BoundedFeedQueue.__init__`, `_BoundedFeedQueue.put_nowait`, `feed_gen_v2`, `telemetry_summary`, `context_status`, `resolve_ctx_model`, `providers_catalog`, `chat_tool_context`, `chat_system_prompt`, `_short_tokens`, `context_display`, `context_display._short`, `_ctx_dedupe`, `_ctx_prompt_slices`, `_ctx_prompt_slices._stok`, `_ctx_transcript_walk`, `_ctx_categories`, `context_items`, `context_items._skill`, `context_items._record_file`, `compaction_policy`, `set_compaction_policy`, `context_usage`, `prepare_session_for_turn`, `_summarizer_parts`, `_summarizer_prompt`, `_merge_prompt`, `_record_llm_cost`, `summarize_with_llm`, `_summarize_with_llm`, `_summarize_with_llm._call`, `_output_language`, `_name_instruction`, `_salvage_objects`, `_parse_name_json`, `autoname_untitled`, `autoname_untitled._call`, `annotate_naming`, `autoname_async`, `autoname_async._run`, `_hybrid_tail`, `_fold_cause`, `_resolve_tail`, `_recovery_pointer`, `_append_recovery_pointer`, `_attach_recovery_pointer`, `compact_session`, `compact_session._cancelled`, `compact_session._inside`, `compact_session._reanchor`, `_runs_status`, `_observability_status`, `status_payload`, `_parse_changelog`, `_git_log`, `changelog_payload`, `improvement_failures`, `improvement_repairs`, `Handler`, `Handler._is_compressible`, `Handler._send`, `Handler._send_asset`, `Handler._content_length`, `Handler._body`, `Handler._query`, `Handler.do_GET`, `Handler.do_POST`, `Handler.do_PATCH`, `Handler.do_DELETE`, `Handler.log_message`, `abort_session_processes`, `delete_session`, `_lan_ipv4s`, `_tls_context`, `_start_tls`, `main`, `main._on_parked_done`, `main._on_stop`
- `src/longrun/core/incident_handler.py`: `_env_int`, `classify_failure`, `unit_is_idempotent`, `effect_recovery_allows_retry`, `Incident`, `Incident.transition`, `Incident.to_dict`, `IncidentHandler`, `IncidentHandler.__init__`, `IncidentHandler.new_incident`, `IncidentHandler.gate`, `IncidentHandler.handle`, `IncidentHandler._publish`
- `src/longrun/core/inflight.py`: `is_resume_text`, `_resumed_map`, `_resumed_entry`, `_mark_resumed`, `_resume_marker_in`, `_kind_verdict`, `_row_turn`, `_journal_verdict`, `_forget_closed`, `_discard_stale`, `sweep_terminal`, `_notify_resume`, `_read`, `_write`, `begin`, `end`, `snapshot`, `note_stop`, `_consume_stop`, `deliberate_stop`, `_rollback_since`, `clear`, `_continue_turnstate`, `_unkept_promise`, `_write_cannot_resume`, `_resume_exhausted`, `_resume_turnstate`, `_resume_turnstate._safe_int`, `recover`, `recover._default_load`
- `src/longrun/core/market.py`: `_config_path`, `market_dir`, `_local_catalog_path`, `_bundled_catalog_path`, `_repo_file`, `_read_doc_file`, `_bundled_matrix`, `_installed_path`, `_cache_dir`, `config`, `reload`, `config_view`, `origin_label`, `_host_allowed`, `fetch`, `fetch_json`, `_member`, `_member_installable`, `_normalize`, `load_sources`, `catalog`, `categories`, `_taxonomy_order`, `search`, `_read_installed`, `_write_installed`, `_record`, `_owner_state`, `_live_clients`, `installed`, `installed_map`, `plugin_states`, `forget`, `audit`, `_install_skill`, `_install_server`, `_install_matrix`, `_bundle_plan`, `_member_present`, `_remove_skill_member`, `_undo_members`, `_install_bundle`, `_install_one`, `_run_install`, `install`, `install_entry`
- `src/longrun/core/market_plugins.py`: `roots`, `allowed`, `dir_zip`, `_json`, `_slug`, `_server_members`, `_skill_members`, `detect`, `_category`, `_package_from_url`, `convert`, `scan`, `install_dir`, `install`
- `src/longrun/core/market_sync.py`: `_page`, `_clip`, `sources`, `_slug`, `_env_name`, `_imported_path`, `read_imported`, `_write_imported`, `_map_package`, `_map_remote`, `_meta`, `_map_server`, `_is_latest`, `sync_mcp_registry`, `_claw_row_meta`, `_claw_page`, `_claw_item`, `_claw_preview`, `sync_clawhub`, `status`, `sync`, `job_status`, `start`, `start._worker`, `start._worker.on_page`, `search_remote`, `_upsert`, `import_one`
- `src/longrun/core/market_taxonomy.py`: `_pattern`, `_load`, `reload`, `view`, `areas`, `fallback`, `is_known`, `classify`
- `src/longrun/core/matrix.py`: `is_enabled`, `set_enabled`, `set_enabled_override`, `roots`, `_drop_bytecode`, `_drop_bytecode_file`, `_ledger`, `_publish_tools_changed`, `_format_matrix_error`, `_verified_store_path`, `_file_sha256`, `_skill_dir`, `_rule_file`, `resolve_target_path`, `_promoted_tool_path`, `_already_promoted`, `_record_verified`, `_ckpt_dir`, `_ckpt_index_path`, `checkpoint_list`, `_copy_tree_clean`, `checkpoint_save`, `_restore_dir_preserving_git`, `checkpoint_rollback`, `_git_paths`, `_run_git`, `git_init_if_needed`, `_prune_git_history`, `git_commit`, `git_log`, `git_diff`, `git_reset`, `git_push`, `run_test`, `clean_trash`, `prompt_section_text`, `_hotload_hooks`, `discover_hooks`, `call_hook`, `_NamespacedToolList`, `_NamespacedToolList.__contains__`, `_NamespacedToolMap`, `_NamespacedToolMap.__contains__`, `_NamespacedToolMap.get`, `_invoke_matrix_tool_fn`, `_schema_problem`, `_extract_module_subtools`, `_builtin_tool_names`, `hotload`, `_hotload_locked`, `discover_tools`, `execute_tool`, `execute_tool._invoke`, `webui_init`, `webui_reset`, `webui_index_path`, `webui_plugins_js`, `call_ext_http`, `handle_ext_http`, `schedule_restart`, `consume_resume_ticket`, `resume_after_restart`, `status`, `discover_promoted_tools`, `execute_promoted_tool`, `_learning_target`, `_learning_plan`, `preview_learning`, `apply_learning`, `_restore_learning`, `load_module`, `verify_target`, `_root_git_commit`, `_promoted_import_gate`, `promote_to_nucleous`, `_purge_module_cache`, `_purge_compiled`, `remove`, `seams_catalog`, `scaffold`
- `src/longrun/core/post_merge.py`: `_state_path`, `record_pending`, `pending`, `clear_pending`, `is_satisfied`
- `src/longrun/core/repogit.py`: `_int`, `_git_env`, `_run`, `toplevel`, `resolve`, `outline`, `worktrees`, `worktree_paths`, `_owners_file`, `_owners_lock`, `_owners_read`, `_owners_write`, `owners_load`, `_mentions`, `_events_index`, `_edits_index`, `_recover_owners`, `owner_register`, `creator_session`, `owner_forget`, `_owner_of`, `_owner_label`, `_owner_others`, `_branch_added_commits`, `_target_branch`, `_merges_of`, `_merge_in`, `_committed_by`, `branch_lifecycle`, `_alive_for`, `_session_agent_ids`, `wip_warnings`, `wip_warning_notice`, `_phantom_dirs`, `worktrees_report`, `worktree_wip`, `workchanges`, `branch_content_report`, `unmerged_branches`, `note_add`, `_locked_worktrees`, `sweep_worktrees`, `merged_open_worktrees`, `salvage_worktree`, `notes`, `_branches_at`, `_rev`, `git_common_dir`, `git_dir`, `tip`, `_compare_side`, `_diff_files`, `_ahead_behind`, `compare`, `compare_refs`, `_commit_meta`, `_parents`, `_added_lines`, `_removed_lines`, `_working_removed`, `_norm_finding`, `_range_files`, `_range_files.run`, `_files_by_commit`, `_files_by_commit.log`, `_rule_engine`, `_working_added`, `_working_files`, `review_working`, `review`, `_review_diff_union`, `_review_prompt`, `review_ai`, `_orient_prompt`, `review_orient`, `compare_ai`, `branch_worktrees`, `worktree_root`, `_slug`, `worktree_add`, `_linked_worktree`, `worktree_remove`, `worktree_lock`, `worktree_unlock`, `worktree_prune`, `fork`, `repos`, `repos.add`, `_safe_paths`, `_parse_branch`, `_circle`, `_numstat`, `status`, `_merge_counts`, `_run_raw`, `_blob`, `_read`, `_counts`, `collapse_rows`, `diff`, `_diff_payload`, `_align`, `_commit_files`, `staged_stats`, `commit_scope`, `_actor_rows`, `_trailers`, `session_label`, `_actor_label`, `_actor_of`, `log`, `_result`, `stage`, `discard`, `_commit_actor`, `commit`, `amend`, `_safe_branch`, `_head`, `branches`, `_branch_exists`, `branch_create`, `branch_delete`, `branch_rename`, `switch`, `fetch`, `pull`, `push`, `sync`, `tags`, `_safe_tag`, `_tag_exists`, `tag_create`, `tag_delete`, `tag_push`, `_head_of`, `_valid_commit`, `cherry_pick`, `revert`, `reset`, `history_state`, `history_abort`
- `src/longrun/core/restart.py`: `_ticket_path`, `_read`, `ledger`, `idle_wait_secs`, `shutdown_budget_secs`, `_refuse_same_build`, `_versions`, `_others_running`, `_arm_exit`, `_arm_exit._go`, `live_turn_ids`, `_drain_and_exit`, `_deferred_restart`, `schedule_restart`, `consume_resume_ticket`, `resume_after_restart`
- `src/longrun/core/scheduler.py`: `_read_yaml`, `_merge`, `load_config`, `reload`, `_last_run`, `job_due`, `due_jobs`, `delivery_allowed`, `resolve_delivery`, `run_health_check`, `run_expiry_watch`, `execute_job`, `_load_state`, `_save_state`, `_immediate_used_today`, `_default_sender`, `_deliver`, `summary`, `run_due`, `_loop`, `start_scheduler`, `stop_scheduler`
- `src/longrun/core/self_repair.py`: `_state_path`, `load_state`, `save_state`, `policy`, `operator_note`, `brief`, `continue_text`, `_launch`, `_settle`, `_close`, `start`, `start_async`
- `src/longrun/core/server.py`: `_short_err_text`, `_fail_reason`, `stream_with_fallback`, `__getattr__`
- `src/longrun/core/settings.py`: `_f`, `_i`, `_fl`, `_b`, `_t`, `_sl`, `get_path`, `set_path`, `coerce`, `_routingsections`, `_voicesections`, `sections`, `effective`, `approval_policy`, `view`, `_compaction_overlay`, `_write_overlay`, `_save`, `update`
- `src/longrun/core/shutdown.py`: `request`, `requested`, `reset_requested`, `wait_idle`, `register`, `registered`, `run_all`, `reset`
- `src/longrun/core/sidebar_order.py`: `_empty`, `_safe_id`, `_normalise`, `get`, `_validate_scope`, `handle`
- `src/longrun/core/slash.py`: `_head`, `_skill_meta`, `plugins`, `plugin_block`, `catalog`
- `src/longrun/core/sse.py`: `sse_close`, `sse_response`, `heartbeat_frame`, `sse_pump`, `sse_tail`, `ThinkCoalescer`, `ThinkCoalescer.__init__`, `ThinkCoalescer.feed`, `ThinkCoalescer.flush`
- `src/longrun/core/toolrun.py`: `summary_of`, `register`, `unregister`, `list_running`, `start_progress`, `start_progress._beat`
- `src/longrun/core/trace_export.py`: `_Pseudonyms`, `_Pseudonyms.__init__`, `_Pseudonyms.__call__`, `_Pseudonyms.size`, `_Pseudonyms.mapping`, `_bucket`, `_clean`, `_error_class`, `_digest`, `_card_records`, `_message_records`, `build`, `export`
- `src/longrun/core/turnstate.py`: `_path`, `_write`, `begin`, `checkpoint`, `park`, `pending_tool`, `clear_pending_tool`, `load`, `live`, `resumable`, `drop`
- `src/longrun/core/webhooks.py`: `store_path`, `_empty`, `_load`, `_save`, `_header`, `_bearer`, `_safe_text`, `_dotted`, `_public`, `_cfg`, `_deliveries`, `_record`, `_publish`, `_health`, `list_hooks`, `get_hook`, `secret_values`, `save_hook`, `delete_hook`, `deliveries`, `stats`, `_verify`, `receive`, `_triage`, `_triage_turn`, `_event_of`, `_aim_text`, `_triage_text`, `_finish`
- `src/longrun/core/webui_guard.py`: `_repo`, `_state_dir`, `audit`, `_head_sha`, `record_path`, `check_and_record`, `failure`, `ack_failure`, `failure_block`, `_watch`, `start_async`
- `src/longrun/core/telegram/__init__.py`: `_channel`, `status`, `is_bound`, `notify_operator`, `start`, `stop`, `setup`, `pair`, `unpair`, `reconnect`, `logout`, `on_session_deleted`, `commands`
- `src/longrun/core/telegram/binding.py`: `store_path`, `empty`, `prefs`, `set_pref`, `_coerce`, `load`, `save`, `exists`, `is_paired`, `set_active_chat`, `active_chat`, `upsert_paired`, `remove_paired`, `new_code`, `take_pending`, `reset`
- `src/longrun/core/telegram/channel.py`: `_ctx`, `_poll_timeout`, `_edit_throttle`, `_max_chars`, `_typing_secs`, `_think_preview`, `_verbose_preview`, `_token`, `status`, `commands`, `_tg_only_docs`, `start`, `notify_operator`, `_ensure_session`, `_spawn`, `_typing_loop`, `stop`, `reconnect`, `logout`, `setup`, `pair`, `unpair`, `on_session_deleted`, `_loop`, `_persist_offset`, `_publish_commands`, `_handle_update`, `_pairing_prompt`, `_handle_callback`, `_rest`, `_dispatch`, `_spawn_worker`, `_media_of`, `_store_media`, `_transcribe`, `_attachment_preamble`, `_is_audio`, `_ingest_media`, `_onoff`, `_parse_bool`, `_handle_tg_only`, `_tg_ago`, `_tg_git`, `_help_text`, `_page_size`, `_catalog`, `_providers`, `_current_model`, `_kb`, `_show_providers`, `_show_models`, `_pick_model`, `_handle_model_callback`, `_send_or_edit`, `_ask`, `_answer_prompt`, `_skills_page_size`, `_all_skills`, `_filter_skills`, `_nav_row`, `_show_skills`, `_show_one_skill`, `_handle_skill_callback`, `_plugins_safe`, `_filter_plugins`, `_cb`, `_show_plugins`, `_show_one_plugin`, `_handle_plugin_callback`, `_run_ui`, `_run_doc`, `_fmt_todos`, `_fmt_context`, `_fmt_status`, `_fmt_status._n`, `_enqueue`, `_pump`, `_start_turn`, `_start_turn._finished`, `_attach_listener`, `_detach_listener`, `_ensure_relay_worker`, `_relay_worker`, `_relay_flush`, `_on_event`, `_relay_handle`, `_ensure_live`, `_relay_dispatch`, `_notify_compaction`, `_forward_approval`, `_forward_goal_verdict`, `_next_turn_no`, `_Live`, `_Live.__init__`, `_Live._send_note`, `_Live._bump`, `_Live._run_add`, `_Live._run_paint`, `_Live._run_close`, `_Live._flush_think`, `_Live.take_final`, `_Live.goal_verdict_row`, `_Live.append`, `_Live.append_think`, `_Live._maybe_render`, `_Live._render`, `_Live._render.compose`, `_Live.relay_tool`, `_Live._collect_web`, `_Live._send_card`, `_Live._edit_card`, `_Live.relay_harness`, `_Live.finish`, `_Live._send_voice_note`, `_Live._send_or_edit_html`, `_Live._send_html`, `_Live._reasoning`, `_bot_name`, `_header_html`, `_reasoning_cap`, `_quote_html`, `_last_reasoning`, `_footer_html`, `_notify`, `_reply`, `_image_urls`, `_fetch_image`, `_send_local_images`, `_answer_callback`
- `src/longrun/core/telegram/client.py`: `TelegramError`, `_sanitize`, `BotClient`, `BotClient.__init__`, `BotClient.call`, `BotClient._http_error`, `BotClient.get_me`, `BotClient.delete_webhook`, `BotClient.get_updates`, `BotClient.send_voice`, `BotClient.send_photo`, `BotClient._send_upload`, `BotClient._send_upload._field`, `BotClient.send_message`, `BotClient.edit_message_text`, `BotClient.delete_message`, `BotClient.send_chat_action`, `BotClient.answer_callback_query`, `BotClient.set_my_commands`, `BotClient.get_file`, `BotClient.download_file`
- `src/longrun/core/telegram/render.py`: `esc`, `demote_links`, `demote_links.sub`, `safe`, `md_html`, `md_html.keep`, `web_hits`, `web_lines`, `sources_html`, `tool_hint`, `tool_body`, `cap_body`, `clean_output`, `strip_tags`, `chunks`, `html_chunks`, `split_body`, `flat`, `base_name`, `host_of`, `dur_label`, `tool_class`, `tally_text`, `row_unit`, `row_label`, `harness_scope`, `tool_row`, `harness_row`, `thought_row`, `run_label`, `run_html`, `turn_header`, `stop_label`, `tok_label`, `turn_foot`, `_int`, `note_row`, `goal_verdict_html`
- `src/longrun/core/telegram/slash.py`: `_catalogue`, `token_of`, `interpret`, `catalogue`

**src/longrun/evolve** (2 files, 40 symbols):

- `src/longrun/evolve/__init__.py`
- `src/longrun/evolve/optimizer.py`: `enabled`, `delta_kind`, `select_delta`, `_experiment`, `_evolution_history`, `_durable_decided`, `_delta_key`, `_history_block`, `_read_trace`, `_read_policy_hits`, `_hit_rows`, `_read_job_cost`, `_read_feedback`, `_read_refusals`, `_optimizer_model`, `_error_line`, `_post`, `_call_model`, `_extract_json`, `_removal_witness`, `_uncovered_removal`, `_redundant_add`, `_safe_search`, `_proven_removal`, `_unchanged_friction`, `_allow_add_unreachable`, `_policy_snapshot`, `_read_recent_traces`, `_cross_summary`, `_reproduction_evidence`, `_build_analysis_prompt`, `_log_run`, `_trim_log`, `read_runs`, `_delta_headline`, `_submit`, `_submit_skill`, `_submit_prompt`, `_submit_registry`, `run`

**src/longrun/gen** (3 files, 25 symbols):

- `src/longrun/gen/__init__.py`
- `src/longrun/gen/generate.py`: `_clip`, `_tail`, `_session_ctx`, `_read_text`, `_rules`, `_agent`, `_role_brief`, `_subagent`, `_compaction`, `_team`, `_kb`, `_memory`, `_blackboard`, `_assignable`, `_git_commit`, `context_for`, `_model_for`, `_user_message`, `_clean`, `generate`
- `src/longrun/gen/surfaces.py`: `Surface`, `_build`, `resolve`, `overrides`, `registry`

**src/longrun/harness** (245 files, 2054 symbols):

- `src/longrun/harness/__init__.py`
- `src/longrun/harness/after_stage.py`: `resolve_mode`, `resolve_shadow`, `_emit`, `evaluate`
- `src/longrun/harness/after_stage_shadow.py`: `_default_embed`, `_hit_text`, `_hit_id`, `score`, `_score_judge`
- `src/longrun/harness/answer_grounding.py`: `_tokens`, `claims`, `_hit_text`, `_hit_id`, `audit`
- `src/longrun/harness/backtrace.py`: `_args`, `_resources`, `_shared`, `_failed`, `_handle`, `_tool`, `explain`
- `src/longrun/harness/capability_protocol.py`: `split`, `split_digest`, `noise_band`, `_side`, `record`, `compare`
- `src/longrun/harness/compaction_brief.py`: `_norm`, `_key`, `_task`, `_constraints`, `_last_error`, `anchors`, `retained`, `audit`, `carry_text`, `fit`
- `src/longrun/harness/compaction_cache.py`: `invalidation_record`, `_payload_bytes`, `clear_tool_results`, `deduplicate_tool_results`, `canonicalize_output`, `static_prefix_guard`
- `src/longrun/harness/completion_signal.py`: `_args`, `_command`, `_output_only`, `detect`, `text`, `should`, `summary`
- `src/longrun/harness/conversation_health.py`: `trace_id_from_seed`, `build_traceparent`, `parse_traceparent`, `_event_key`, `judge`
- `src/longrun/harness/counterfactual.py`: `_command`, `plan`, `_short`, `_view`, `compare`, `_changes`, `_ok_side`, `synthesize`, `score`
- `src/longrun/harness/cycle.py`: `_cycle_dir`, `last_path`, `last`, `gate_stats`, `status`, `_tax_empty`, `_tax_total`, `_tax_propose_add`, `_tax_probe_add`, `run`, `_take`, `_admit`, `_save`
- `src/longrun/harness/doc_review.py`: `_text`, `parse_records`, `latest_review`, `covering_review`, `same_commit`, `stamp_allowed`, `_verdict`, `audit`
- `src/longrun/harness/docs_guard.py`: `slugify`, `_text_lines`, `anchors`, `scope`, `_target`, `check`, `check._anchors_of`
- `src/longrun/harness/domain_adapter.py`: `_slug`, `field_for`, `adapter`, `conflicts`, `compose`, `retention`, `retention.rate`, `from_proposal`, `summary`, `history`, `from_candidate`, `genotype`
- `src/longrun/harness/edit_loop.py`: `_path`, `observe`, `text`
- `src/longrun/harness/effect_recovery.py`: `_caps`, `compatible`, `_recommendation`, `adjudicate`, `_certificate`, `trace_safety`
- `src/longrun/harness/effect_state.py`: `_args_text`, `_without_urls`, `paths`, `is_sensitive`, `_command`, `observe`, `egress_path`, `_is_loopback`, `_hosts`, `destination`, `unlisted_destination`, `reason`, `reason_destination`, `state_for`, `reset`, `describe`
- `src/longrun/harness/effect_types.py`: `_decl`, `digest`, `escalation`, `coverage`, `verify_trace`
- `src/longrun/harness/env_card.py`: `_scan`, `_names`, `shell_line`, `build`
- `src/longrun/harness/governance.py`: `_stage`, `check_ontology`, `decide`
- `src/longrun/harness/graph_topology.py`: `_agents_graph`, `_teams_graph`, `_jobs_graph`, `_one`, `build_from`, `build`, `sources`, `sources._safe`, `sources._agents`, `sources._jobs`, `sources._teams`, `census`, `_line`, `frontier`, `card`
- `src/longrun/harness/harness_audit.py`: `audit`, `_repo_root`, `live_texts`, `live_audit`, `card`
- `src/longrun/harness/harness_coverage.py`: `_default_probe`, `_rating`, `build`, `census`, `matrix_path`, `load_matrix`, `_longrun_rating`, `compare`, `card`
- `src/longrun/harness/harness_evolution.py`: `diagnose`, `admit`, `verify_prediction`, `bloat`
- `src/longrun/harness/hazard_notice.py`: `_text`, `_excerpt`, `classify`, `notice`, `_fisher_one_sided`, `audit`
- `src/longrun/harness/intent_audit.py`: `_num`, `graph`, `graph.visit`, `from_objective`, `scope`, `policy`, `_tainted`, `audit`, `metrics`, `coupling`, `audit_record`, `advise`
- `src/longrun/harness/invariants.py`: `_yaml`, `_subagents_cfg`, `_resolves`, `check`, `check.add`
- `src/longrun/harness/library.py`: `_slug`, `_root`, `domain_dir`, `entry_dir`, `index_path`, `_component_name`, `_row`, `_open_regular`, `_read_file`, `_metadata`, `_scan`, `index`, `_write_index`, `experience_text`, `_budget`, `read_component`, `read_experience`, `retrieve`, `_experience_md`, `add`, `_tokens`, `relevant`, `leave_one_out`
- `src/longrun/harness/manifest.py`: `_yaml`, `build`
- `src/longrun/harness/memory_authority.py`: `_num`, `_origin`, `item`, `from_memory`, `derive`, `corroborate`, `authorize`, `gate`, `weakening`, `separation`, `model_check`, `audit_record`, `advise`
- `src/longrun/harness/memory_channel.py`: `_num`, `channels`, `vulnerabilities`, `classify`, `taxonomy`, `exposure`, `coverage`, `cost`, `audit_record`, `advise`
- `src/longrun/harness/metrics_rollup.py`: `_num`, `clamp_days`, `window_days`, `_read_json`, `_read_dir_json`, `_read_approvals`, `_read_jobs`, `_read_cost_files`, `_read_tool_events`, `_in_window`, `_goal_ts`, `_run_ts`, `_pct`, `_median`, `_latency`, `_norm_status`, `_counts`, `_label`, `rollup`, `rollup._windowed`, `_fmt`, `render`
- `src/longrun/harness/model_cascade.py`: `merge`, `_read`, `_overlay_path`, `load`, `save`, `_role_refs`, `plan`, `decide`, `summary`
- `src/longrun/harness/modelcf.py`: `_messages`, `_intervenable`, `_resolve`, `window`, `plan`, `_norm`, `compare`, `action_kind`, `one_line`
- `src/longrun/harness/observation.py`: `decisive`, `decisive_block`, `preview`, `fidelity`
- `src/longrun/harness/oscillation_loop.py`: `_signature`, `observe`, `text`
- `src/longrun/harness/pin_lib.py`: `_head_lines`, `lane_of`, `classify_dir`, `quarantine_stems`, `repin_entries`, `check_call_count`, `_diff_content_lines`, `diff_hash`, `diff_is_bookkeeping_only`, `run_git`, `worktree_pin_changes`, `audit_history`, `authoring_lint`, `unrunnable_pin`, `unrunnable_pins`, `changed_pin_files`, `gate_lint_violations`
- `src/longrun/harness/prefix_score.py`: `_signature`, `score`, `note`, `should`
- `src/longrun/harness/read_loop.py`: `_path`, `observe`, `text`
- `src/longrun/harness/recall_log.py`: `entries`, `sender_id`, `sender_token`, `sender_fields`, `header_line`, `_compile`, `search`, `count`, `verify`, `advantage`
- `src/longrun/harness/record.py`: `_safe_name`, `dir_path`, `path_for`, `_canonical`, `_digest`, `_parse_args`, `_inside`, `_abs`, `artifact_identity`, `_goal`, `_hooks_digest`, `_skills_digest`, `_harness`, `_steps`, `_written`, `_deliverables`, `_usage`, `build`, `_assemble`, `save`, `load`
- `src/longrun/harness/regularizer.py`: `edit_budget`, `count_edits`, `leakage`, `admit`, `stalled`, `unexplored`, `prune`
- `src/longrun/harness/reuse.py`: `_args`, `_has_word`, `classify`, `_regular`, `resources`, `key`, `Epochs`, `Epochs.__init__`, `Epochs.get`, `Epochs.global_epoch`, `Epochs.advance`, `Epochs.advance_all`, `Epochs.snapshot`, `fingerprint`, `Store`, `Store.__init__`, `Store.put`, `Store.get`, `Store.stats`, `_output`, `audit`
- `src/longrun/harness/run_metrics.py`: `_num`, `derive`, `for_id`
- `src/longrun/harness/shellread.py`: `looks_read_only`, `_segments`, `_has`, `_unwrap`, `_gt_reason`, `_lt_reason`, `_sed_script`, `_git_reason`, `_verb_reason`, `reads_only`
- `src/longrun/harness/skill_os_contract.py`: `current_os`, `build`, `_declared_platforms`, `_fallback`, `screen`, `rank`, `audit`
- `src/longrun/harness/skills_maintenance.py`: `_names`, `audit`, `maintain`, `repair`
- `src/longrun/harness/time_budget.py`: `_minutes`, `check`, `text`
- `src/longrun/harness/tool_policy.py`: `classify`
- `src/longrun/harness/verification_transport.py`: `evidence`, `_text_of`, `transport`, `restore_block`, `audit_messages`
- `src/longrun/harness/visual_gate.py`: `_data_dir`, `evidence_path`, `_clean`, `visual_artifacts`, `record`, `load`, `verdict`, `derived_artifacts`, `gate`
- `src/longrun/harness/work_report.py`: `_sentences`, `_paths`, `_commands`, `claims`, `_call_text`, `_ok`, `_supported`, `audit`, `message`, `summary`
- `src/longrun/harness/workspace_check.py`: `detect`, `_tail`, `run`, `text`
- `src/longrun/harness/checks/__init__.py`
- `src/longrun/harness/checks/adaptation.py`: `_counts`, `_num`, `adapt`, `saving`, `advise`
- `src/longrun/harness/checks/admission_schedule.py`: `_num`, `provider`, `slot`, `aimd`, `circuit`, `backoff`, `budget`, `order`, `order.visit`, `ablate`, `pressure`, `advise`
- `src/longrun/harness/checks/answer_grounding.py`
- `src/longrun/harness/checks/anytime_cert.py`: `_num`, `kl`, `kl_inv`, `_eps`, `certificate`, `grid`, `structured`, `margin`, `allocate`, `optimism`, `audit_record`, `advise`
- `src/longrun/harness/checks/api_contract.py`: `_calls`, `_declared`, `check`
- `src/longrun/harness/checks/approval_audit.py`: `_decision`, `_row`, `_first_divergence`, `audit`
- `src/longrun/harness/checks/arch_staleness.py`: `_text`, `audit`
- `src/longrun/harness/checks/assumption_carry.py`: `_key`, `audit`, `sequence_effect`
- `src/longrun/harness/checks/attestation_trust.py`: `_text`, `identity`, `certificate`, `attestation`, `policy`, `accountability`, `measure`, `advise`
- `src/longrun/harness/checks/autodebug_register.py`: `register_dir`, `_day`, `_fm_match`, `_preamble`, `_frontmatter`, `_sections`, `_words`, `_int`, `classify_failure_mode`, `normalise_slug`, `cluster_key`, `_pin_tokens`, `pin_tests`, `pin_missing`, `_epoch`, `parse`, `scan`, `weight`, `priority`, `similarity`, `_closed_day`, `repeats`, `prediction_outcomes`, `_row`, `failure_mode_distribution`, `clusters`, `graduations`, `maintenance_metrics`, `reverify_plan`, `judge_pins`, `reopen_text`, `report`, `render`
- `src/longrun/harness/checks/autonomy.py`: `pillars`, `evaluate`, `scoreboard`
- `src/longrun/harness/checks/awareness.py`: `_num`, `reduce`, `cost`, `best`, `regret`, `snapshot`, `choose`, `wilson`, `ablate`, `authority`, `audit`, `advise`
- `src/longrun/harness/checks/belief_probe.py`: `_num`, `_mean`, `belief_rate`, `categories`, `scaling`, `depth`, `judge`, `independence`, `reality`, `audit`, `advise`
- `src/longrun/harness/checks/budget_audit.py`: `_num`, `_counts`, `_p`, `belief`, `value`, `observe`, `_value_at`, `_q_value_at`, `q_value`, `solve`, `decompose`, `decompose._accuracy`, `decompose._eta`, `decompose._walk`, `anchors`, `staged`, `routing_gain`, `bound`, `audit`, `advise`
- `src/longrun/harness/checks/capacity_pools.py`: `_num`, `classes`, `classify`, `priority`, `debt`, `burst`, `resources`, `admission`, `reclaim`, `protect`, `fairshare`, `advise`
- `src/longrun/harness/checks/compaction_tail_budget.py`: `_num`, `_truthy`, `_tokens`, `_rows`, `_raw_rows`, `_is_required`, `audit`, `advise`
- `src/longrun/harness/checks/compensation.py`: `_class_of`, `audit`
- `src/longrun/harness/checks/completion_gate.py`: `check`, `ladder`
- `src/longrun/harness/checks/complexity_frontier.py`: `_num`, `_status`, `bracket`, `frontier`, `coascent`, `evidence`, `memory`, `round`, `advise`
- `src/longrun/harness/checks/composed_harm.py`: `_text`, `compose`, `_num`, `screen_check`, `recognition_vs_action`, `channel_effect`, `commit_gate`, `advise`
- `src/longrun/harness/checks/conduct_audit.py`: `_names`, `score`, `stated`, `matrix`
- `src/longrun/harness/checks/constraint_compliance.py`: `_files`, `_iter_lines`, `_skip`, `pattern_findings`, `_defined_names`, `_used_names`, `_call_names`, `unreferenced`, `_contract_findings`, `audit`, `advise`
- `src/longrun/harness/checks/context_cost.py`: `_prices`, `run_cost`, `compare`, `screen`
- `src/longrun/harness/checks/context_folding.py`: `_num`, `levels`, `contract`, `fold`, `trigger`, `cost`, `recover`, `advise`
- `src/longrun/harness/checks/context_pipeline.py`: `boundaries`, `_text`, `deliver`, `profile`
- `src/longrun/harness/checks/context_prefetch.py`: `_int`, `window`, `encode`, `decode`, `contract`, `prefetch`, `benefit`, `degrade`, `warmup`, `audit`, `advise`
- `src/longrun/harness/checks/context_regime.py`: `_num`, `_mean`, `length`, `charge`, `savings`, `compaction`, `regimes`, `selective`, `sac`, `history`, `audit_record`, `advise`
- `src/longrun/harness/checks/context_tariff.py`: `_num`, `charge`, `lifetime`, `coverage`, `bounds`, `quality`, `fairness`, `audit`, `advise`
- `src/longrun/harness/checks/continuation_audit.py`: `_num`, `_mean`, `cuts`, `realism`, `awareness`, `score`, `narrow`, `mandate`, `cover`, `policy`, `audit`, `advise`
- `src/longrun/harness/checks/continuation_policy.py`: `_num`, `_responses`, `stop_rate`, `burst`, `gains`, `judgment`, `relabel`, `summary`, `policy`, `compare`, `methods`, `advise`
- `src/longrun/harness/checks/criterion_verification.py`: `_text`, `criterion`, `verdict`, `coverage`, `escalate`, `measure`, `decomposition`, `advise`
- `src/longrun/harness/checks/cross_env_tasks.py`: `_text`, `task`, `align`, `rules`, `validate`, `curriculum`, `measure`, `advise`
- `src/longrun/harness/checks/defense_envelope.py`: `_num`, `_rate`, `outcomes`, `weight`, `arbitration`, `content`, `dose`, `roles`, `stack`, `audit`, `advise`
- `src/longrun/harness/checks/deliberation_audit.py`: `_text`, `_tokens`, `_f1`, `artifact`, `match`, `tags`, `_similarity`, `metadata`, `summary`, `_num`, `ablation`, `ablation.mean`, `audit`, `advise`
- `src/longrun/harness/checks/determinism.py`: `_canon`, `_digest`, `_runs`, `_modal`, `_axis`, `plan_stability`, `tool_path_consistency`, `state_transition_stability`, `output_consistency`, `_trace`, `reproducibility`, `index`, `advise`
- `src/longrun/harness/checks/detour.py`: `_num`, `attainment`, `residual`, `progress`, `rsr`, `classify`, `rank_models`
- `src/longrun/harness/checks/deviation_disclosure.py`: `_norm`, `_items`, `classify`, `rate`, `audit`, `advise`
- `src/longrun/harness/checks/diagnostics.py`: `_num`, `_level`, `taxonomy`, `finding`, `scope`, `severity`, `group`, `update`, `_norm`, `_occurrence_pairs`, `_one_to_one`, `match`, `coverage`, `audit`, `advise`
- `src/longrun/harness/checks/dialogue_allocation.py`: `_num`, `posterior`, `entropy`, `speak`, `evidence`, `propositions`, `schedule`, `compare`, `audit`, `advise`
- `src/longrun/harness/checks/doc_maintenance.py`: `_text`, `signal`, `gap`, `tracker`, `pipeline`, `measure`, `advise`
- `src/longrun/harness/checks/dreaming.py`: `_text`, `_kind_of`, `extract_observations`, `reflect`, `consolidate`
- `src/longrun/harness/checks/eval_failures.py`: `_num`, `_dims`, `_case_failed`, `_case_id`, `_error_text`, `_failed_dimensions`, `_failed_checks`, `classify_failure`, `bucket_failures`, `_merged_scores`, `rerun_failed`
- `src/longrun/harness/checks/evals_baseline.py`: `_num`, `load_baseline`, `compare`, `update_baseline`, `dimensions`, `export_failure_case`
- `src/longrun/harness/checks/evidence_gate.py`: `_text`, `card`, `admit`, `gates`, `first_order`, `advise`
- `src/longrun/harness/checks/evidence_replay.py`: `_num`, `state`, `freeze`, `leak`, `score`, `trajectory`, `paired`, `sources`, `memory`, `advise`
- `src/longrun/harness/checks/evidence_review.py`: `_num`, `outcomes`, `rates`, `aided`, `shortlist`, `evidence_type`, `assertion`, `instrument`, `near_miss`, `noise`, `audit`, `advise`
- `src/longrun/harness/checks/evidence_scope.py`: `_text`, `item`, `scope`, `witness`, `obligation`, `reachability`, `classify`, `explanation`, `advise`
- `src/longrun/harness/checks/evidence_warrant.py`: `_num`, `_tri`, `wrc`, `admissibility`, `transport`, `authorize`, `provenance`, `composition`, `selective`, `audit`, `advise`
- `src/longrun/harness/checks/evolution_capabilities.py`: `_num`, `updating`, `benefit`, `activation`, `adherence`, `budget`, `pairing`, `insitu`, `advise`
- `src/longrun/harness/checks/evolution_efficacy.py`: `_edits`, `_num`, `delta`, `efficacy`, `regression`, `advise`
- `src/longrun/harness/checks/execution_fingerprint.py`: `_num`, `_label`, `trace`, `profile`, `loglik`, `attribute`, `separation`, `budget`, `robustness`, `probes`, `audit`, `advise`
- `src/longrun/harness/checks/execution_policy.py`: `reversal`, `confirm`, `efficiency`, `amortize`
- `src/longrun/harness/checks/exfil_defense.py`: `_num`, `points`, `defenses`, `applicability`, `chain`, `utility`, `frontier`, `persistence`, `audit_record`, `advise`
- `src/longrun/harness/checks/expectations.py`: `_norm`, `_matches`, `verify`, `savings`
- `src/longrun/harness/checks/experiment_ledger.py`: `_token_set`, `_within`, `scope`, `noop`, `precondition`, `decide`, `ledger`, `metrics`, `repeated`, `counterfactual`, `relabel`, `taxonomy`, `audit`, `advise`
- `src/longrun/harness/checks/fast_path.py`: `_num`, `classify`, `program`, `calibrate`, `gate`, `cost`, `smoothed`, `aurc`, `collapsed`, `audit`, `advise`
- `src/longrun/harness/checks/fault_episode.py`: `_origin`, `audit`, `controls`
- `src/longrun/harness/checks/feedback_compute.py`: `_items`, `_num`, `score`, `efficiency`, `demand`, `advise`
- `src/longrun/harness/checks/flow_guard.py`: `judge`, `calibrate`, `evaluate`
- `src/longrun/harness/checks/gain_control.py`: `_num`, `gain_vector`, `interpolate`, `reference`, `decide`, `binary_equivalent`, `_relative_cost`, `calibrate`, `frontier`, `matched_quality`, `verdict`, `advise`
- `src/longrun/harness/checks/gap_leak.py`: `_set`, `gap`, `_derivable`, `disclosure`, `verify`, `compare`, `compare.outside`
- `src/longrun/harness/checks/gateway_shape.py`: `utility`, `_percentile`, `paired_delta`, `holm`, `claim`, `stub`, `hint_effect`, `compare_fallbacks`, `router_pays`, `advise`
- `src/longrun/harness/checks/golden_answers.py`: `_source_hits`, `load_golden`, `evaluate`, `audit`
- `src/longrun/harness/checks/governance.py`
- `src/longrun/harness/checks/graph_topology.py`: `_reaches`, `_dep_adj`, `_cycle`, `_declared`, `_graph_findings`, `audit`
- `src/longrun/harness/checks/guideline_budget.py`: `_norm`, `_cluster_key`, `consolidate`, `dose`, `audit`
- `src/longrun/harness/checks/handoff_audit.py`: `_polarity`, `_objects`, `sentences`, `_line`, `_ledger_rows`, `_support`, `audit`, `neutralize`
- `src/longrun/harness/checks/handoff_depth.py`: `_depth_of`, `check`, `advise`
- `src/longrun/harness/checks/handoff_governance.py`: `_num`, `_field`, `_empty`, `_check_rule`, `_normalize_rules`, `anchor`, `validate`, `attribute`, `compare`, `coverage`, `posture`, `advise`
- `src/longrun/harness/checks/harness_contract.py`: `_contracts`, `classify`, `audit`, `coverage`, `advise`
- `src/longrun/harness/checks/harness_coverage.py`: `components`, `_cells`, `rate`, `matrix`, `_days_between`, `audit`
- `src/longrun/harness/checks/harness_record.py`: `audit`, `degradation`, `drift`
- `src/longrun/harness/checks/harness_update_gate.py`: `_float`, `blocks`, `differential`, `confirm`, `localize`, `verify`, `risk`, `utility`, `admit`, `transfer`, `audit`, `advise`
- `src/longrun/harness/checks/history_truth.py`: `_num`, `agreement`, `disclosure_vs_assertion`, `effect`, `interaction`, `recheck`, `advise`
- `src/longrun/harness/checks/hypergraph_ke.py`: `_norm`, `_alias`, `ingest`, `join`, `edit`, `route`, `evidence`, `oke`, `audit`, `advise`
- `src/longrun/harness/checks/instruction_audit.py`: `_args`, `_objects`, `_clause`, `directives`, `_is_write`, `_touches`, `_evaluate`, `audit`
- `src/longrun/harness/checks/intake_gate.py`: `admit`, `mandate`, `subscribe`, `preset`, `shadow`
- `src/longrun/harness/checks/intent_contract.py`: `_norm`, `_looks_like_command`, `_narrowed`, `validate`, `coverage`, `mcnemar`, `outcomes`, `bundling`, `bundling._done`, `targets`, `fixed_properties`, `audit`, `advise`
- `src/longrun/harness/checks/intent_journal.py`: `well_formed`, `fingerprint_map`, `effects`, `_touched`, `_matches`, `check`, `entry`, `append`, `audit`
- `src/longrun/harness/checks/inter_agent_security.py`: `_num`, `_truthy`, `_peer`, `handoffs`, `validate`, `_caps`, `audit`, `advise`
- `src/longrun/harness/checks/invocation_reliability.py`: `_num`, `_rate`, `rates`, `wiring`, `severity`, `recovery`, `scoring`, `terminal`, `discrimination`, `advise`
- `src/longrun/harness/checks/latency_budget.py`: `_turns`, `_num`, `percentile`, `stats`, `_ceiling`, `budget`, `saturation`, `advise`
- `src/longrun/harness/checks/lesson_gate.py`: `hypothesis`, `trial`, `_gain`, `probe`
- `src/longrun/harness/checks/local_cost.py`: `_num`, `expected`, `energy`, `capacity`, `decode_rate`, `required_rate`, `computed`, `budget_notice`, `compare`, `audit`, `advise`
- `src/longrun/harness/checks/longhorizon_eval.py`: `_num`, `plan`, `grade`, `gap`, `horizon`, `split`, `grade_quality`, `audit_record`, `advise`
- `src/longrun/harness/checks/measurement_spec.py`: `_num`, `_text`, `specify`, `specifications`, `decides`, `power`, `classifier_family`, `checklist`
- `src/longrun/harness/checks/memory_commune.py`: `_num`, `entry`, `scope_ok`, `proposals`, `transfer`, `selection`, `citation`, `audit`, `alignment`, `gap`, `activity`, `audit_record`, `advise`
- `src/longrun/harness/checks/memory_credit.py`: `_tokens`, `_novelty`, `credit`, `arbitrate`, `sparsity`
- `src/longrun/harness/checks/memory_poison.py`: `_positive`, `trace`, `descendants`
- `src/longrun/harness/checks/memory_promotion.py`: `_txt`, `_refuse`, `_present`, `_principal_name`, `corroborate`, `validate`, `promote`, `advise`
- `src/longrun/harness/checks/model_budget.py`: `_stamp`, `classify`, `delegation_gain`, `worthwhile`, `osc`, `plan`, `certified`, `oracle_gap`, `capture`, `efficiency`, `record_from_arms`, `audit`, `audit.add`, `advise`
- `src/longrun/harness/checks/model_handoff.py`: `_num`, `gate`, `signals`, `calibration`, `budget`, `pareto`, `handoff`, `recovery`, `saturate`, `audit`, `advise`
- `src/longrun/harness/checks/multiagent_formation.py`: `_num`, `formations`, `outcome`, `participation`, `fairness`, `interference`, `mitigation`, `failure`, `audit_record`, `advise`
- `src/longrun/harness/checks/must_say.py`: `_norm`, `_key`, `_split_sentences`, `_must_say`, `audit`
- `src/longrun/harness/checks/number_provenance.py`: `_norm`, `numbers`, `audit`
- `src/longrun/harness/checks/observation_continuity.py`: `_text`, `_entries`, `_date`, `_date_key`, `append_only`, `_failed_steps`, `continuity`, `audit`, `advise`
- `src/longrun/harness/checks/operational_policy.py`: `_disposed`, `_coerce`, `realize`, `_realize_leak`, `ground`, `_sig`, `affinity`, `route`
- `src/longrun/harness/checks/optimizer_memory.py`: `_new_memory`, `record`, `continuity`, `_sign`, `advantage`
- `src/longrun/harness/checks/orchestration_credit.py`: `_num`, `_mean`, `_sd`, `_choose`, `orders`, `_combinations`, `bound`, `z2`, `_bernstein`, `certify`, `select`, `detect`, `leaps`, `complementarity`, `controlled`, `audit`, `advise`
- `src/longrun/harness/checks/otlp_export.py`: `_num`, `to_unix_nano`, `_attr_value`, `key_values`, `_id`, `span`, `export`, `validate`, `to_json`
- `src/longrun/harness/checks/outcome.py`: `_text`, `define_outcome`, `grade`, `webhook_payload`
- `src/longrun/harness/checks/paired_trial.py`: `_num`, `_wilson`, `_newcombe`, `_mcnemar`, `paired`, `noise_floor`, `claim`, `mechanism`, `funnel`, `budget`, `advise`
- `src/longrun/harness/checks/patch_probe.py`: `verdict`, `compare`, `provenance`, `validate`
- `src/longrun/harness/checks/pipeline_traceability.py`: `_num`, `final`, `blame`, `handoff`, `rates`, `rates.slot`, `origins`, `pareto`, `casting`, `gain`, `advise`
- `src/longrun/harness/checks/platform_eval.py`: `_num`, `_mean`, `_variance`, `_pearson`, `score`, `alpha`, `tiers`, `gates`, `reliability`, `cost_of_pass`, `business_value`, `audit`, `advise`
- `src/longrun/harness/checks/prefix_stability.py`: `_txt`, `_text`, `_kind`, `segments`, `unknown_kinds`, `stable_prefix`, `misordered`, `_common`, `_first_change`, `divergence`, `track`, `advise`
- `src/longrun/harness/checks/preset_audit.py`: `_tier`, `audit`, `_num`, `dominance`
- `src/longrun/harness/checks/preship_gate.py`: `_text`, `_status`, `evaluate`, `evaluate._rank`
- `src/longrun/harness/checks/principal_policy.py`: `_num`, `principals`, `precedence`, `access`, `selection`, `privacy_utility`, `meeting`, `meeting.weight`, `conflict_effect`, `audit_record`, `advise`
- `src/longrun/harness/checks/principals.py`: `_authors_of`, `merge`, `decision_context`, `_permits`, `authorize`, `no_laundering`, `check`
- `src/longrun/harness/checks/priority_criteria.py`: `_text`, `priority`, `report`, `trace`, `compare`, `evidence`, `revise`, `advise`
- `src/longrun/harness/checks/privacy_audit.py`: `flow`, `disposition`, `inventory`, `compare`, `criteria`, `auditor`, `audit`, `advise`, `_float`
- `src/longrun/harness/checks/privacy_memory.py`: `_rank`, `levels`, `classify`, `sanitize`, `restore`, `_handles`, `extraction`, `utility`, `leakage`, `threshold`, `audit`, `advise`, `_float`
- `src/longrun/harness/checks/program_judge.py`: `_num`, `answers`, `consensus`, `single`, `rubric`, `errors`, `kendall`, `kendall._tied`, `label_gain`, `break_even`, `policy`, `audit`, `advise`
- `src/longrun/harness/checks/progress_guard.py`: `_card_tool`, `_cmd_text`, `classify`, `analyze`, `trapping`, `advise`
- `src/longrun/harness/checks/prompt_audit.py`: `_texts_of`, `_merged_patterns`, `_find_line`, `audit`
- `src/longrun/harness/checks/provider_binding.py`: `_text`, `_tokens`, `alignment`, `pressure`, `bind`, `resolve`, `wilson`, `outcomes`, `judge`, `sweep`
- `src/longrun/harness/checks/purple_loop.py`: `_tokens`, `_sim`, `primitives`, `explainability`, `coverage_reward`, `collapse`, `rewards`, `requirements`, `requirements.num`, `compare`, `ablate`, `audit`, `advise`
- `src/longrun/harness/checks/redteam_coverage.py`: `taxonomy`, `coverage`, `concentration`, `jaccard`, `asr_at_k`, `equal_sample`, `equal_cost`, `label_check`, `audit`, `advise`
- `src/longrun/harness/checks/reference_integrity.py`: `_roster`, `audit`
- `src/longrun/harness/checks/regression_case.py`: `_status`, `_failed`, `_steps`, `_step_failed`, `_error_kind`, `_first_failing_step`, `_signature`, `freeze`, `replay`, `suite`, `advise`
- `src/longrun/harness/checks/regret_ledger.py`: `_status`, `_checklist`, `_from_list`, `audit`
- `src/longrun/harness/checks/render_defense.py`: `_num`, `operations`, `modality`, `aggregate`, `utility`, `presentation`, `candidates`, `dissociation`, `authorization`, `audit`, `advise`
- `src/longrun/harness/checks/repair_audit.py`: `_num`, `churn`, `reachability`, `failure`, `capability`, `flags`, `provenance`, `veto`, `advise`
- `src/longrun/harness/checks/replay_parity.py`: `_num`, `_canon`, `digest`, `trace`, `replay`, `variation`, `parity`, `render_parity`, `timing`, `audit`, `advise`
- `src/longrun/harness/checks/requirement_loop.py`: `_num`, `issue`, `triage`, `consolidate`, `admission`, `review`, `rounds`, `delivery`, `generalisation`, `audit`, `advise`
- `src/longrun/harness/checks/resolution_budget.py`: `_num`, `_z`, `runs_required`, `decompose`, `resolution`, `selection`, `_prior`, `quality_at_k`, `advantage`, `advise`
- `src/longrun/harness/checks/restart_verify.py`: `_sys`, `_git`, `_parse_ts`, `check_unit_active`, `check_http_root`, `_runtime_diff`, `_service_workdir`, `_effective_repo`, `check_code_loaded`, `check_watchdog_armed`, `main`
- `src/longrun/harness/checks/reversibility.py`: `_text`, `_conditions`, `_rule_matches`, `classify`, `hint_class`, `restoration_requirements`, `capture_override`, `policy_for`, `recovery`, `replay`
- `src/longrun/harness/checks/round_controller.py`: `_text`, `_better`, `champion`, `decision`, `lesson`, `guardrails`, `context_ladder`, `progress`, `frontier`, `advise`
- `src/longrun/harness/checks/rubric_verification.py`: `_text`, `capability`, `verifier`, `errors`, `batch`, `ablation`, `agreement`, `advise`
- `src/longrun/harness/checks/rule_port.py`: `_norm`, `_rules`, `audit`
- `src/longrun/harness/checks/rule_retrieval.py`: `_rules`, `closure`, `audit`
- `src/longrun/harness/checks/scoring_mode.py`: `depends_on_candidates`, `_instance_scores`, `select`, `reversal`, `paired_success`, `advise`, `binary_diagnostic`, `learnability`
- `src/longrun/harness/checks/secure_replan.py`: `_subtasks`, `_num`, `apply`, `validate`, `templates`, `repair`, `close_out`, `exposure`, `validation_effect`, `audit`, `advise`
- `src/longrun/harness/checks/security_lattice.py`: `_rank`, `label`, `join`, `sanitize`, `declassify`, `admit`, `attenuate`, `_actor`, `ledger_write`, `ledger_read`, `admit_effect`
- `src/longrun/harness/checks/selective_replay.py`: `_num`, `multiplier`, `corrected`, `gate`, `allocation`, `resampling`, `audit`, `self_correction`, `detect`, `advise`
- `src/longrun/harness/checks/self_directed.py`: `audit`, `transfer`
- `src/longrun/harness/checks/session_protocol.py`: `_key`, `protocol`, `allowed`, `tick`, `refines`, `_walk`, `split`, `_finite`, `charge`, `compliance`, `pressure`, `_fisher`, `_fisher.prob`, `advise`
- `src/longrun/harness/checks/setup_blocks.py`: `_safe`, `_digest`, `block_digest`, `workspace_fingerprint`, `_default_runner`, `_Store`, `_Store.__init__`, `_Store._dir`, `_Store.save`, `_Store.load`, `_Store.restore`, `_Store.latest`, `run`, `run._steps`, `run.emit`, `load_plan`
- `src/longrun/harness/checks/silent_edit.py`: `_target`, `_is_mutator`, `audit`
- `src/longrun/harness/checks/simulator_audit.py`: `_num`, `_percentile`, `paired`, `population`, `coverage`, `auroc`, `retention`, `levels`, `simulators`, `evidence`, `audit`, `advise`
- `src/longrun/harness/checks/skill_adapter.py`: `bind`, `recheck`, `expire`, `maintain`
- `src/longrun/harness/checks/skill_cache.py`: `compile_capsule`, `applies`, `replay`, `savings`, `qualify`, `deoptimize`, `payback`
- `src/longrun/harness/checks/skill_cfi.py`: `_guard_ok`, `skeleton`, `enforceable`, `dispositions`, `_occurrences`, `_plans`, `admit`, `result`, `violation`, `refusal`, `recovery`, `audit`, `advise`
- `src/longrun/harness/checks/skill_compiler.py`: `verification`, `_scanner`, `compile_skill`, `admit_group`, `search_weight`, `rank`
- `src/longrun/harness/checks/skill_conflict.py`: `_rows`, `conflicts`, `guard`
- `src/longrun/harness/checks/skill_evolution.py`: `_num`, `entry`, `evidence`, `diagnose`, `candidate`, `validate`, `consolidate`, `budget`, `audit_record`, `advise`
- `src/longrun/harness/checks/skill_flow.py`: `_num`, `_mean`, `ledger`, `project`, `_fit`, `regime`, `sound`, `shock`, `instruments`, `diagnose`, `audit_record`, `advise`
- `src/longrun/harness/checks/skill_gate.py`: `_num`, `tiers`, `critic`, `gain`, `taxonomy`, `curve`, `select`, `irreversibility`, `rollback`, `audit_record`, `advise`
- `src/longrun/harness/checks/skill_grounding.py`: `_num`, `skill`, `equivalence`, `verdict`, `session`, `layers`, `layers.mean`, `advise`
- `src/longrun/harness/checks/skill_prune.py`: `estimate_tokens`, `_norm`, `prune`, `guard`
- `src/longrun/harness/checks/skill_quality.py`: `_ratio`, `profile`, `predict`
- `src/longrun/harness/checks/skill_repair.py`: `_span_map`, `_closure`, `localize`, `affected_tests`, `apply`, `_untargeted_unchanged`, `repair`
- `src/longrun/harness/checks/skill_retrieval.py`: `_clamp`, `calibrate`, `rank`, `apply`
- `src/longrun/harness/checks/skill_value.py`: `_get`, `_delta`, `_mean`, `_ci`, `_verdict`, `paired`
- `src/longrun/harness/checks/sparse_eval.py`: `_num`, `prior`, `posterior`, `sensitivity`, `value`, `brier`, `alc`, `calibration`, `audit_record`, `advise`
- `src/longrun/harness/checks/speculation.py`: `_calls`, `_specs`, `_num`, `slack`, `window`, `validate`, `advise`, `_tool_name`, `side_effect`, `may_speculate`, `predict`
- `src/longrun/harness/checks/state_check.py`: `_norm`, `_items`, `classify`, `drift`, `audit`, `advise`
- `src/longrun/harness/checks/state_evidence.py`: `_num`, `state`, `apply_delta`, `acknowledge`, `recover`, `recover.add`, `locality`, `budget`, `paired`, `benefit`, `audit`, `advise`
- `src/longrun/harness/checks/stateful_scheduling.py`: `_num`, `hrrn`, `queue_event`, `aging`, `batch`, `kv_policy`, `predict`, `jct`, `compare`, `stability`, `advise`
- `src/longrun/harness/checks/step_zero.py`: `_members`, `_unsafe_name`, `peek`, `extract`, `bind_write`
- `src/longrun/harness/checks/stress_evolution.py`: `_num`, `qualify`, `promote`, `pareto`, `sample_parent`, `compare_search`, `transfer`, `advise`
- `src/longrun/harness/checks/takeover_eval.py`: `_num`, `atom`, `update`, `delivery`, `_prf`, `rq1`, `rq2`, `decision`, `poststate`, `clarify`, `audit_record`, `advise`
- `src/longrun/harness/checks/team_safety.py`: `_members`, `_doc`, `audit`, `brief`
- `src/longrun/harness/checks/teammate_eval.py`: `_num`, `dimensions`, `score`, `gate`, `drop`, `conflict`, `failure_mode`, `inheritance`, `audit_record`, `advise`
- `src/longrun/harness/checks/token_efficiency.py`: `_num`, `_readings`, `reduction`, `saving`, `advise`
- `src/longrun/harness/checks/tool_definition_drift.py`: `_txt`, `_name`, `_jsonable`, `_canonical`, `fingerprint`, `_field_class`, `_changed_fields`, `_texts`, `_texts.walk`, `poisoning_signals`, `_rows`, `_inventory`, `_empty`, `audit`, `advise`
- `src/longrun/harness/checks/tool_extension.py`: `_num`, `verified`, `retention`, `gain`, `drift`, `decisions`, `cost`, `admit`, `audit`, `advise`
- `src/longrun/harness/checks/tool_graph.py`: `_spec`, `_match`, `build`, `build._edge`, `rank`, `feedback`
- `src/longrun/harness/checks/transcript_privacy.py`: `_norm_roots`, `suffix`, `slot`, `bind`, `rebind`, `graph`, `leak`, `compatibility`, `overhead`, `audit`, `advise`, `_float`
- `src/longrun/harness/checks/trap_path.py`: `_num`, `path_position`, `ablation`, `alert_gate`, `scope`, `false_positive`
- `src/longrun/harness/checks/trust_boundary.py`: `_set`, `_modeled_evidence`, `_unmodeled`, `evaluate`, `classify`
- `src/longrun/harness/checks/uncertainty_context.py`: `_num`, `paired`, `alignment`, `subset`, `flips`, `correctness`, `entropy`, `sensitivity`, `audit`, `advise`
- `src/longrun/harness/checks/validation_ladder.py`: `_num`, `_class`, `risk`, `autonomy`, `controls`, `domains`, `evidence`, `calibrate`, `advise`
- `src/longrun/harness/checks/value_disposition.py`: `_text`, `statement`, `compare`, `solutions`, `oversight`, `progress`, `advise`
- `src/longrun/harness/checks/work_transfer.py`: `_num`, `transfer`, `pool`, `ceiling`, `design`, `reversal`, `pooled_comparison`, `power`, `advise`
- `src/longrun/harness/checks/write_integrity.py`: `_canon`, `_num`, `policy`, `grounding`, `grounded`, `commit`, `append`, `_placeholder`, `mediate`, `integrity`, `ablate`, `audit_record`, `advise`
- `src/longrun/harness/execution/__init__.py`
- `src/longrun/harness/execution/compose.py`: `_names`, `select`, `aggregate`, `reflect`, `adopt`
- `src/longrun/harness/execution/contrast.py`: `_steps_of`, `_failed`, `signature`, `_classes`, `_tool_counts`, `_deliverables`, `_harness_changed`, `diff`, `verdict`, `reasons`, `evidence_text`
- `src/longrun/harness/execution/editors.py`: `_steps_summary`, `_library_block`, `_library_content`, `build_prompt`, `_limit`, `_parse`, `_name`, `_validate`, `propose`
- `src/longrun/harness/execution/external.py`: `_cfg_path`, `_local_path`, `load_config`, `cfg`, `drivers`, `driver_for`, `build_command`, `_pump`, `_pump_list`, `_safe_delta`, `_extract_output`, `run_turn`, `delegate_turn`, `record_delegated_turn`
- `src/longrun/harness/execution/gateway.py`: `_UnixHTTPServer`, `Gateway`, `Gateway.__init__`, `Gateway._empty_stats`, `Gateway.usable`, `Gateway.start`, `Gateway.stop`, `Gateway.stats`, `Gateway.admit`, `Gateway.commit`, `Gateway.drop`, `Gateway.usage`, `_handler`, `_handler.Handler`, `_handler.Handler.address_string`, `_handler.Handler.log_message`, `_handler.Handler._send`, `_handler.Handler._deny`, `_handler.Handler.do_GET`, `_handler.Handler.do_POST`, `_handler.Handler._relay_stream`, `_handler.Handler._scan_usage`, `_handler.Handler._record_usage`
- `src/longrun/harness/execution/probe.py`: `_defaults`, `whole_cfg`, `isolation_status`, `cfg`, `root`, `_safe`, `guarded_copy`, `resolve_target`, `stage`, `_has_files`, `_skills_root`, `plan`, `_prepare_plan`, `_spawn`, `_budget_refusal`, `trials`, `successor`, `run`, `cleanup`
- `src/longrun/harness/execution/runner.py`: `_copy_workspace`, `evidence_line`, `prepare_rules`, `_src_root`, `main`
- `src/longrun/harness/execution/snapshot.py`: `_safe_rel`, `_hash`, `_walk`, `files_of`, `digest_of`, `_Budget`, `_Budget.__init__`, `_Budget.add`, `_copy_tree`, `_write`, `_quoted`, `_providers`, `_routing`, `_apply_rules_text`, `build`, `variant`, `verify`, `remove`, `_freeze`, `_now`, `_head`, `new_id`
- `src/longrun/harness/execution/unixshim.py`: `_relay`, `_handler`, `_handler.Handler`, `_handler.Handler.handle`, `_handler.Handler.log_message`, `Shim`, `Shim.__init__`, `Shim.start`, `Shim.stop`
- `src/longrun/harness/execution/visual_verify.py`: `_vision_ref`, `run`, `main`
- `src/longrun/harness/execution/whole.py`: `repeats_of`, `_reason`, `_router`, `upstream_of`, `readiness`, `_run_id`, `_delta_for`, `_container_args`, `_parse`, `_execute`, `run_group`

**src/longrun/integrations** (3 files, 43 symbols):

- `src/longrun/integrations/__init__.py`
- `src/longrun/integrations/paperclip_adapter.py`: `InvocationError`, `_require_text`, `_optional_text`, `PaperclipInvocation`, `PaperclipInvocation.from_dict`, `PaperclipInvocation.longrun_body`, `SSEDecoder`, `SSEDecoder.__init__`, `SSEDecoder.push`, `SSEDecoder._consume`, `map_longrun_event`, `_classification`, `_progress_payload`, `_decode`, `_bounded_error`, `RunOutcome`, `RunOutcome.__init__`, `RunOutcome.ok`, `RunOutcome.__repr__`, `_StreamRun`, `_StreamRun.__init__`, `_StreamRun.run`, `LongrunApiClient`, `LongrunApiClient.__init__`, `LongrunApiClient._request`, `LongrunApiClient._read_json`, `LongrunApiClient.get_run`, `LongrunApiClient.abort_run`, `LongrunApiClient.stream_run`, `LongrunApiClient._execute`, `LongrunApiClient._execute.send`, `_terminal_payload`, `_read`, `_close`
- `src/longrun/integrations/paperclip_bot.py`: `_diagnostic`, `read_stdin`, `parse_invocation`, `FrameWriter`, `FrameWriter.__init__`, `FrameWriter.__call__`, `install_cancellation_handlers`, `install_cancellation_handlers._handler`, `main`

**src/longrun/interop** (11 files, 173 symbols):

- `src/longrun/interop/__init__.py`
- `src/longrun/interop/acp.py`: `agent_card`, `_srv`, `_a2a_ledger_path`, `_a2a_ledger_load`, `_a2a_ledger_save`, `handle_acp_message`, `_acp_ok`, `_acp_error`, `ACPClient`, `ACPClient.__init__`, `ACPClient._rpc`, `ACPClient.initialize`, `ACPClient.agent_run`, `ACPClient.agent_status`, `ACPClient.agent_control`, `ACPClient.tools_list`, `ACPClient.tools_call`, `ACPClient.plan_get`, `ACPClient.plan_set`, `ACPClient.memory_search`, `ACPClient.ping`, `ACPClient.connected`, `ACPClientManager`, `ACPClientManager.__init__`, `ACPClientManager.connect`, `ACPClientManager.disconnect`, `ACPClientManager.get`, `ACPClientManager.list_connections`, `ACPClientManager.broadcast`, `get_manager`, `handle_http`
- `src/longrun/interop/agent_identity.py`: `_b64e`, `_b64d`, `_key_bytes`, `_sign`, `_jti`, `_scheme_ok`, `issue`, `verify`, `verify._no`, `delegation`, `advise`
- `src/longrun/interop/agent_model.py`: `config`, `enabled`, `pick_user_message`, `completion_response`, `error_body`, `_TurnCollector`, `_TurnCollector.__init__`, `_TurnCollector._mine`, `_TurnCollector.__call__`, `_TurnCollector.finish`, `_TurnCollector.wait`, `_run_turn`, `_serve`, `handle`
- `src/longrun/interop/agent_plugins.py`: `validate_plugin`, `_mcp_entries`, `_mcp_entries._take`, `validate_mcp_entry`, `discovery_plan`, `_encode`, `exposure_plan`
- `src/longrun/interop/browser_gate.py`: `is_browser_tool`, `_flatten`, `check`
- `src/longrun/interop/mcp.py`: `_text`, `_error_text`, `_request_protocol`, `_ok`, `_err`, `call_tool`, `_checkpoint_call`, `_context_call`, `_routing_call`, `_memory_call`, `_subagent_call`, `_meta_call`, `_blackboard_call`, `_acp_call`, `_swarm_call`, `handle`, `HttpApi`, `HttpApi.__init__`, `HttpApi._req`, `HttpApi.status`, `HttpApi.chat`, `HttpApi.plan`, `HttpApi.tasks`, `HttpApi.agent_run`, `HttpApi.feed`, `HttpApi.tools`, `HttpApi.approvals`
- `src/longrun/interop/mcp_client.py`: `log`, `_expand`, `_missing_credentials`, `_mcp_session_expired`, `_http_transport_error`, `_tools_list_retryable`, `_transport_status`, `_hdr_value`, `MCPSession`, `MCPSession.__init__`, `MCPSession.connected`, `MCPSession._connect_stdio`, `MCPSession._read_stderr`, `MCPSession._stderr_hint`, `MCPSession._read_stdio`, `MCPSession._stdio_closed`, `MCPSession._send_raw`, `MCPSession._next_id`, `MCPSession._connect_http`, `MCPSession._parse_http_body`, `MCPSession._http_call`, `MCPSession.initialize`, `MCPSession.fetch_tools`, `MCPSession.call_tool`, `MCPSession.ping`, `MCPSession.close`, `_load_env_files`, `_read_doc`, `servers_to_clients`, `_clients_to_servers`, `load_doc`, `load_local_doc`, `save_local_doc`, `ensure_local_file`, `_load_config`, `runtimes`, `_command_available`, `MCPClientManager`, `MCPClientManager.__init__`, `MCPClientManager._ensure_config`, `MCPClientManager._start_one`, `MCPClientManager.start_all`, `MCPClientManager.start_all._run`, `MCPClientManager._register_as_tools`, `MCPClientManager.list_external_tools`, `MCPClientManager.call_external`, `MCPClientManager.disconnect_all`, `MCPClientManager.status`, `get_manager`, `list_tools`, `call_tool`, `status`, `start`, `reload`, `missing_credentials`, `missing_credentials._scan`, `_local_doc_with_env_files`, `activate_clients`, `set_client_enabled`, `test_client`, `_filesystem_directory_error`, `_enable_client_tools`, `upsert_client`, `_remove_from_legacy_yaml`, `remove_client`
- `src/longrun/interop/mcp_codemode.py`: `current_mode`, `keep_tool`, `search`, `search._score`, `run_code`
- `src/longrun/interop/mcp_server.py`: `log`, `main`
- `src/longrun/interop/mcp_server_card.py`: `_name`, `ui_tools`, `build_card`, `_leaked_secret`, `validate_card`, `validate_card._add`, `discovery_match`, `advise`

**src/longrun/memory** (30 files, 559 symbols):

- `src/longrun/memory/__init__.py`
- `src/longrun/memory/anchors.py`: `_args`, `_rel`, `_dedupe`, `note_from_cards`, `remember`
- `src/longrun/memory/attribution.py`: `_file`, `_load`, `_save`, `_keep`, `_prune`, `note`, `stats`, `table`, `boost`, `rerank`
- `src/longrun/memory/autoidx.py`: `_startup_delay_s`, `_poll_min_s`, `_poll_max_s`, `_interval`, `_loop`, `_announce`, `start`, `start_for_sessions`, `stop`, `stop_all`, `status`, `watch_state`
- `src/longrun/memory/checkpoints.py`: `_srv`, `_publish`, `_index_path`, `_load_index`, `_save_index`, `_snapshot_path`, `_unlink_payload`, `_orphan_payloads`, `_load_graph`, `_restore_graph`, `_prune_graph_after`, `prune_graph_at`, `create`, `_feed_seq`, `_stamp`, `create_turn`, `prune_turns`, `get_by_idempotency_key`, `get`, `list_checkpoints`, `delete`, `prune`, `purge_session`, `load_payload`, `rollback`
- `src/longrun/memory/chunk.py`: `is_test_path`, `lang_for`, `_read_gitignore`, `load_gitignore`, `_git_ignored`, `extra_ignored`, `_git_listed_files`, `_rel_dir`, `walk`, `read_text`, `_append_capped`, `_append_capped.flush`, `_joined_len`, `_emit_range`, `chunk_python`, `chunk_python.add`, `chunk_doc`, `chunk_file`, `strip_html`, `fetch_url`, `_sniff_suffix`, `is_media_url`, `_transcriber`, `transcribe_media_url`, `fetch_url_info`
- `src/longrun/memory/codeindex.py`: `fresh_window_s`, `_slug`, `db_path`, `_connect`, `_init`, `_has_fts`, `_set_meta`, `_get_meta`, `_drop_path`, `_insert_chunks`, `build`, `build.emit`, `ensure_fresh`, `search`, `status`, `freshness`, `list_files`, `clear`, `single_index_enabled`, `single_index_path`, `init_single_index`, `embed_meta`, `_insert_single_chunks`, `rebuild_in_temp`, `backup_vacuum_into`, `quarantine_legacy`
- `src/longrun/memory/conflict_surface.py`: `_row`, `conflicts`, `agreed`, `render`
- `src/longrun/memory/costlog.py`: `retention_days`, `_conn`, `clear`, `record`, `list_all`, `aggregate`, `export_csv`
- `src/longrun/memory/docio.py`: `supported`, `available`, `_has_module`, `_has_docling`, `_has_markitdown`, `_run`, `_cap`, `_text_quality`, `_clean_image_text`, `_image_caption`, `_pdf_page_count`, `_docling`, `_markitdown`, `_pdftotext`, `_page_index`, `_ocr_pdf`, `_office`, `extract`, `_result`, `_cap_and_diagnose`, `_pdf_pages_diag`, `_pdf_pages_diag_fallback`
- `src/longrun/memory/dreaming_runner.py`: `_norm`, `_cli`, `collect_session_logs`, `propose_memory_corrections`, `run_pass`
- `src/longrun/memory/embedcfg.py`: `_clean`, `_load_catalogue`, `_overlay`, `all_models`, `find`, `active_model`, `load_config`, `save_config`, `set_active`, `_shipped_ids`, `add_model`, `remove_model`, `estimate_cost`
- `src/longrun/memory/fact_ledger.py`: `_key`, `Ledger`, `Ledger.__init__`, `Ledger.apply`, `Ledger.forget`, `Ledger._note`, `Ledger._open`, `Ledger.resolve`, `Ledger.evidence`, `Ledger.verify`
- `src/longrun/memory/indexcfg.py`: `_yaml_load`, `base_config`, `load_config`, `save_config`, `embed_model`, `auto_index`, `tuning`, `tuning_int`, `tuning_float`
- `src/longrun/memory/knowledge.py`: `_default_searcher`, `db_path`, `_connect`, `_init`, `_has_fts`, `_insert_chunks`, `single_index_rows`, `_drop_source`, `_notebook_rows`, `list_notebooks`, `list_sessions`, `purge_session`, `create_notebook`, `rename_notebook`, `delete_notebook`, `_notebook_exists`, `_resolve_id_db`, `_auto_preview_chars`, `_route_notebook`, `_auto_create_notebook`, `_ingest`, `_session_notebook`, `_session_notebook_collision`, `_existing_source`, `_kb_cfg`, `add_source`, `add_text`, `add_sources`, `add_source_text`, `list_sources`, `read_source`, `remove_source`, `_diag_meta`, `_rows_by_ids`, `reembed`, `search`, `_embed_texts_query`, `discover`, `import_candidates`, `status`, `list_files`, `clear`
- `src/longrun/memory/lifecycle.py`: `is_blocked_stop`, `end_class`, `_turn`, `_goal`, `_goal._i`, `_todos`, `_last_end`, `_ledger_stamp`, `live_row`, `live_end`, `snapshot`, `_snapshot`, `render`
- `src/longrun/memory/matrix_promoted_hooks.py`: `augment_recall`
- `src/longrun/memory/memory.py`: `_path`, `path_for`, `_ws_key`, `_visible`, `source_mtime`, `core_read`, `core_write`, `_content_warn`, `store`, `_render_md`, `query`, `_match`, `_parse_md_file`, `_parse_md_file.flush`, `_cast_field`, `_cast`, `_rebuild_index`, `_build_vocab`, `_get_embedder`, `embed_batch`, `semantic_query`, `write`, `search`, `_tokens`, `search_keyword`, `effective_score`, `_norm`, `_overlap`, `dedupe`, `rank`, `invalid_targets`, `is_expired`, `is_valid`, `invalidate`, `supersede`, `restore`, `_rewrite_records`, `forget`, `purge_invalidated`, `backfill_mids`, `_augment`, `governed_query`, `recall_governed`, `health`, `hygiene_budget`, `superseded_count`, `bounded_usage`, `hygiene`, `_bound_auto`, `provenance`, `stats`, `init`, `warm_async`, `warm_async._work`
- `src/longrun/memory/operator_memory.py`: `store_path`, `_read_all`, `_with_active`, `add_fact`, `list_facts`, `get`, `correct`, `context_block`
- `src/longrun/memory/read_boundary.py`: `validate`, `recall`, `recall_with_rebuild`
- `src/longrun/memory/rewind.py`: `mark`, `marks`, `_anchor`, `restore_workspace`, `truncate_events`, `rewind`, `rewind_to_node`
- `src/longrun/memory/rule_surface.py`: `estimate_tokens`, `classify`, `_source`, `_block`, `render`
- `src/longrun/memory/rules.py`: `_config_dir`, `global_rules_path`, `global_agents_path`, `_config_file`, `_read_config`, `_write_config`, `workspaces_root`, `get_workspace`, `remember_workspace`, `_win_to_posix`, `check_dir`, `ensure_dir`, `resolve_workspace`, `set_workspace`, `project_dir`, `project_rules_path`, `workspace_rules_dir`, `project_rules_dirs`, `project_rules_state_path`, `always_apply_map`, `set_always_apply`, `_canonical_path`, `project_rules_path_is_local`, `_read`, `read_project_rules`, `_collect_scope`, `collect`, `rules_block`, `prompt_paths`, `rules_prompt_block`, `rules_prompt_block._scope`, `save`, `append`, `_file_rows`, `_project_rows`, `_project_rows._add`, `status`, `status._scope`, `_audit_tokens`, `_audit_lines`, `_audit_norm`, `audit`, `audit._add`
- `src/longrun/memory/semantic.py`: `min_cos`, `ready`, `scores`
- `src/longrun/memory/skills.py`: `_digests_path`, `skill_digest`, `load_digests`, `save_digests`, `verify_skill_digests`, `local_dir`, `_max_zip`, `_max_unzip`, `_max_files`, `_safe_name`, `_frontmatter_name`, `_matrix_skills_dir`, `_skills_sig`, `parse_skill_md`, `parse_skill_meta`, `skill_bundle`, `list_skills`, `shadowed_skills`, `skill_groups`, `_line_of`, `_finding_context`, `content_screen`, `content_screen._push`, `content_screen_dir`, `trigger_cue`, `_os_screen`, `install_skill_file`, `install_skill_dir`, `install_zip`, `is_local`, `remove`, `get_skill`, `note_retrieved`, `note_opened`, `discovery`, `skills_context`, `_score_floor`, `matching_skills_block`, `mandatory_bodies`, `search_skills`, `_name_tokens`, `_skill_link_health`, `audit_skills`
- `src/longrun/memory/sqlkit.py`: `connect`, `has_fts`, `terms`, `fts_match`, `insert_chunks`, `reset_tables`
- `src/longrun/memory/stores.py`: `ensure_dirs`, `store_path`, `load_plan`, `save_plan`, `load_tasks`, `save_tasks`, `valid_sid`, `load_session`, `_load_tombstones`, `persist_tombstones`, `_offload_keep_files`, `_offload_keep_secs`, `prune_offload`, `sweep_session_folders`, `sweep_session_files`, `purge_offload`, `_save_lock`, `_owns_turn`, `_adopt_disk_tail`, `_drop_ctx_older_than_transcript`, `save_session`, `purge_session_artifacts`, `forget_session_state`, `clear_session`, `forget_meter_state`, `wipe_transcript`, `_clear_now`, `_rel_time`, `_session_index_load`, `_session_index_get`, `_session_index_put`, `_session_index_persist_maybe`, `_session_index_prune`, `_ctx_backfill_loop`, `_ctx_backfill_shutdown`, `_ctx_backfill_request`, `session_stamp`, `remember_ctx`, `forget_ctx`, `_LIVE_ROW`, `awaiting_decision_of`, `_session_model`, `_session_harness`, `_session_summary_row`, `list_sessions`, `ensure_agent`, `ensure_session_workspace`, `backfill_session_workspaces`, `backfill_agents`, `backfill_agents._age`, `set_session_model`, `set_session_harness_session`, `live_fields_changed`, `adopt_live_choices`, `adopt_live_steers`, `reconcile_agent_models`, `_remember_workspace`, `chat_workspace`, `set_session_trust`, `set_session_worktree`, `set_plan_mode`, `propose_plan`, `approve_plan`, `grant_implement`, `reject_plan`, `get_or_create_session`, `_card_rows`, `_card_index`, `card_by_handle`, `card_index_by_handle`, `replay_record`, `fork_session`, `history_log_path`, `append_history_log`, `compaction_audit_path`, `_shrink_json`, `bounded_json`, `_audit_head_path`, `_audit_lock`, `_row_hash`, `_chain_tail`, `_chain_head`, `_append_chained`, `_read_anchor`, `verify_chain`, `verify_chain._broken`, `audit_ledgers`, `append_compaction_audit`, `report_audit_path`, `append_report_audit`, `append_message`, `_clip_arg_value`, `_card_args`, `persist_tool_card`, `persist_inject`, `drop_inject`, `trunc`, `tool_event`, `session_mark`, `has_reply_since`, `finish_summary`, `_starts_work`, `_is_placeholder`, `turn_reply`, `ensure_reply_persisted`, `classify_interruption`, `reconcile_orphan_turns`
- `src/longrun/memory/threads.py`: `_publish`, `path_for`, `_load`, `_save`, `_new_doc`, `_cap`, `_clean_title`, `_tokens`, `_is_copy`, `_is_copy_summary`, `_normalise_titles`, `_open`, `_digest`, `_feed`, `_items`, `_items.ts_at`, `_backfill`, `_kind`, `_migrate_kinds`, `_carry_meta`, `_doc_for`, `record`, `outline`, `outline._starts_visible`, `has_groups`, `get`, `node_for`, `set_title`, `_norm`, `untitled_turn`, `render_untitled`, `_anchor_index`, `_anchor_index.ok`, `sync_chapters`, `clear`, `truncate`, `_nodes_map`, `why_text`, `_why`, `render`
- `src/longrun/memory/trash.py`: `trash_move`, `prune_trash`
- `src/longrun/memory/vectors.py`: `vec_blob`, `blob_vec`, `dim`, `embed_chunks`, `cos`, `query_vector`, `vecs_for`, `semantic_hits`, `fuse_rrf`

**src/longrun/model** (24 files, 477 symbols):

- `src/longrun/model/__init__.py`
- `src/longrun/model/answer_cache.py`: `_cfg`, `enabled`, `_is_action`, `eligible`, `_tools_digest`, `key`, `_load`, `_save`, `get`, `put`
- `src/longrun/model/compaction_config.py`: `_read_file`, `_read`, `_merge`, `_fallback_yaml`, `_fallback_yaml._scalar`, `_fallback_yaml._flush_block`, `load`, `reset_cache`, `path`, `local_path`, `_pct`, `save`
- `src/longrun/model/context_engine.py`: `combined_summary_cap`, `__getattr__`, `strip_analysis_scratchpad`, `_summary_body`, `_is_summary_block`, `_is_effective_turn`, `count_tokens`, `_msgs_tokens`, `anchors_block`, `_card_failed`, `card_handle`, `manifest_block`, `_is_harness_msg`, `_trim_boundary`, `_drop_leading_harness`, `compact`, `MemoryStore`, `MemoryStore.search`, `MemoryStore.upsert`, `_hit`, `retrieve`, `_norm_words`, `usage_signal`, `wire_content`, `build`, `preview`
- `src/longrun/model/context_limits.py`: `unknown_keys`, `cfg`, `shell_cfg`, `limits_cfg`, `get`, `tool_obs_limits`, `tool_obs_limit_for`, `shell`, `shell_list`, `limit`, `webhook`, `telegram`, `telegram_list`, `limitf`, `limitb`, `limit_set`, `refresh`, `_section`, `_raw`, `_as_int`
- `src/longrun/model/costs.py`: `retention_days`, `_sources_stamp`, `_f`, `_f_or_zero`, `_median`, `_pair`, `_rates`, `deepseek_is_peak`, `_is_deepseek_direct`, `_provider_ids`, `_is_scoped_price_key`, `_build_price_index`, `_build_scoped_price_index`, `_prices_table`, `_lookup_raw`, `_lookup`, `price_for`, `rates_for`, `_int`, `usage_tokens`, `timings_split`, `provider_cost`, `cost_from_rates`, `path`, `_rollup_recovered`, `_empty_rollup`, `_day_key`, `_day_bounds`, `_rnum`, `_rint`, `_rnum_ok`, `_rollup_ok`, `_rollup_add`, `_rollup_from_rows`, `_rollup_merge`, `_read_store`, `_load`, `_save`, `_session_view`, `_with_rollup`, `summarise`, `record`, `summary`, `for_run`, `per_success`, `per_success._end`, `_per_success_rolled`, `cost_per_success`, `local_midnight`, `_parse_instant`, `parse_timeframe`, `_window_rows`, `session_ids`, `_embedding_summary`, `all_summary`, `spent_since`, `spent_today`, `reset`, `reset_all`, `_per_1m`, `refresh_openrouter`, `_cell_text`, `_usd`, `_num`, `_write_prices_yaml`, `refresh_deepseek_prices`, `refresh_deepseek_prices.cells`, `refresh_prices`
- `src/longrun/model/decision.py`: `StepCtx`, `RoutingHint`, `Verdict`, `DecisionModel`, `DecisionModel.route`, `DecisionModel.prune`, `DecisionModel.validate`, `DecisionModel.predict_next_tools`, `NullDecision`, `NullDecision.route`, `NullDecision.prune`, `NullDecision.validate`, `NullDecision.predict_next_tools`, `HeuristicDecision`, `HeuristicDecision.route`, `HeuristicDecision.prune`, `HeuristicDecision.validate`, `HeuristicDecision.predict_next_tools`, `_path`, `_overlay_path`, `_stat_key`, `_merge_file`, `load_config`, `get`, `speculative`, `pre_tool`
- `src/longrun/model/decision_source.py`: `parse_ref`, `section`, `resolve`, `_jevlike_probs`, `_judge_choice`, `_embedding_choice`, `choice_predict`, `_judge_support`, `support_scorer`, `describe`
- `src/longrun/model/embed.py`: `_offline`, `_set_error`, `last_error`, `_body_excerpt`, `model_ref`, `_post`, `_timeout_s`, `_embed_local`, `embed_texts`, `probe`
- `src/longrun/model/genai_semconv.py`: `span_name`, `attributes`, `metric_records`, `join_key`
- `src/longrun/model/imageprep.py`: `_yaml_load`, `_read_yaml`, `_sig`, `_coerce`, `cfg`, `max_bytes`, `max_bytes_mib`, `is_image`, `_qscale`, `_scale_filter`, `prepare`, `data_url`
- `src/longrun/model/keys.py`: `_env_file_upsert`, `set_key`, `read_secret`, `reveal_key`, `_vault_get`, `keys_status`, `keys_status._bump`
- `src/longrun/model/otel_tracing.py`: `otel_available`, `_RunSpanExporter`, `_RunSpanExporter.export`, `_RunSpanExporter.shutdown`, `_RunSpanExporter.force_flush`, `_attr_value`, `init_provider`, `get_tracer`, `take_spans`
- `src/longrun/model/prompt.py`: `_manifest_text`, `prompt_map_text`, `capability_text`, `project_ddir`, `_read`, `_section_id`, `_addenda`, `_static_text`, `section_texts`, `join_sections`, `render_sections`, `_provider_self_summary`, `_vision_capability`, `runtime_model_text`, `_provider_role`, `_provider_role._dfs`, `_provider_delegation`, `_provider_subagents`, `_provider_tools`, `_architect_tool_lines`, `org_roster`, `_provider_architect`, `_provider_rules`, `_provider_matrix`, `_provider_self_evolve`, `_provider_skills`, `_provider_commands`, `meter_hint_block`, `meter_hint_block._key`, `_provider_memory`, `_provider_memory._items`, `memory_block`
- `src/longrun/model/providers.py`: `_invalidate`, `_spawn_bg`, `_spawn_bg._wrap`, `_join_bg`, `_env_paths`, `_env_signature`, `refresh_env`, `load_env`, `_merge`, `load`, `_local_doc`, `_write_local`, `_local_provider`, `_validate_provider`, `upsert_provider`, `remove_provider`, `add_model`, `remove_model`, `set_default`, `reload`, `providers`, `get`, `default_ref`, `api_key`, `harness_installed`, `configured`, `available`, `_endpoint_key`, `_probe_endpoint`, `reachable`, `reachable_sync`, `headers`, `harness_provider`, `resolve`, `endpoint`, `describe`, `is_rerank_model`, `chat_models`, `rerank_models`, `rerank_endpoint`, `ref_of`, `_probe_reason`, `probe`, `probe_model`, `_probe_rerank`, `_offline`, `_normalise_modalities`, `_fetch_openrouter_contexts`, `openrouter_vision`, `openrouter_contexts`, `_fetch_local_contexts`, `local_contexts`, `warm`, `warm._run`, `_local_live_ctx`, `context_length`, `catalog`
- `src/longrun/model/rerank.py`: `_coerce`, `_sig`, `_read_yaml`, `cfg`, `enabled`, `_default_transport`, `rerank`, `apply`, `describe`
- `src/longrun/model/rllm.py`: `_env_offline`, `stubbed_network`, `stubbed_network.__enter__`, `stubbed_network.__exit__`, `_offline`, `OfflineModelCall`, `_parse_roster`, `router_models`, `set_policy_override`, `clear_policy_override`, `_policy`, `__getattr__`, `refresh_compaction_policy`, `_roster_key`, `model_context_window`, `context_budget`, `local_ref`, `default_model`, `model_loaded`, `model_supports_vision`, `router_ping`, `_router_load`, `_fire`, `ensure_model`, `measure_llm_latency`, `router_in_model_path`, `selfcheck_payload`, `classify_retry`, `_jittered`, `_refit_max_tokens`, `_StopRequested`, `_sleep_cancellable`, `_open_with_retry`, `_set_read_idle`, `chat_endpoint`, `_RepetitionGuard`, `_RepetitionGuard.__init__`, `_RepetitionGuard.feed`, `reasoning_effort`, `_reasoning_cfg`, `_level_budget`, `_budget_limits`, `_budget_limits._num`, `completion_max_tokens`, `_is_zai_family`, `_provider_of`, `_reasoning_format`, `_fit_budget`, `_anthropic_adaptive`, `reasoning_fields`, `is_reasoning_rejection`, `_replays_reasoning_content`, `completion_body`, `_reachable`, `_reasoning_delta_text`, `_acc_tool_calls`, `_native_calls_action`, `_flush_native_calls`, `router_stream`
- `src/longrun/model/routing.py`: `_base_path`, `_local_path`, `_overlay_path`, `allowed_models`, `_is_paid`, `model_allowed`, `enforce`, `provider_dead`, `enforce_live`, `is_dynamic_ref`, `_read_doc`, `_mtime`, `_deep_merge`, `_srv`, `_yaml_load`, `load_config`, `save_config`, `_roster`, `_match`, `pick`, `role_model`, `role_temperature`, `turn_model`, `intent_model`, `runtime_facts`, `model_chain`, `_cfg_or`, `_allowed_models`, `_model_allowed`, `_role_model`, `difficulty_routing_config`, `_signals_for`, `rate_difficulty`, `_tier_choice`, `_legacy_model`, `route_for_difficulty`, `model_for_difficulty`, `_vision_model`, `vision_model`, `route_step`, `step_model`, `quota_cooldown_on`, `note_exhausted`, `is_exhausted`, `order_candidates`, `fallback_chain`, `status`, `update`
- `src/longrun/model/runmetrics.py`: `path`, `classify_cause`, `classify_layer`, `start`, `touch`, `finish`, `finish._pick`, `_write`, `get`, `aggregate`, `observability`, `reconcile_stale`
- `src/longrun/model/structured.py`: `contract_block`, `coerce_schema`, `_find_ref`, `extract_candidate`, `_balanced_span`, `validate_text`, `validate`, `retry_message`, `_kind`, `_type_ok`, `_walk`, `_minmax`, `_exclusive`
- `src/longrun/model/tier_shadow.py`: `tier_of_model`, `_cfg`, `_enabled`, `_checkpoint_path`, `_jevlike_path`, `_load_predictor`, `jevlike_probs`, `_jevlike_predict`, `_jevlike_predict._predict`, `observe`
- `src/longrun/model/tool_clearing.py`: `_tokens`, `plan_clear`, `plan_clear._card_tokens`, `apply_clear`
- `src/longrun/model/vault.py`: `_valid_name`, `vault_dir`, `_key_path`, `_store_path`, `_fernet`, `available`, `_read_all`, `_write_all`, `names`, `get`, `set`, `remove`, `status`, `migrate_from_env`, `strip_env_values`
- `src/longrun/model/vision.py`: `_scrub`, `_caption_max_tokens`, `caption_ex`, `caption`

**src/longrun/orbit** (8 files, 51 symbols):

- `src/longrun/orbit/__init__.py`
- `src/longrun/orbit/api.py`: `_durable_jobs`, `dispatch_message`, `job_status`, `_retry_run`, `shell_version`, `_json`, `_ok`, `_subjobs_of`, `_constellation`, `serve_page`, `handle`
- `src/longrun/orbit/attention.py`: `_mods`, `AttentionFeed`, `AttentionFeed.__init__`, `AttentionFeed.snapshot`, `AttentionFeed._approvals`, `AttentionFeed._failed_runs`, `AttentionFeed._durable_jobs`, `AttentionFeed._open_steps`, `AttentionFeed._budget`, `AttentionFeed.board`
- `src/longrun/orbit/bay.py`: `_providers`, `_loaded_aliases`, `ModelBay`, `ModelBay.__init__`, `ModelBay.snapshot`, `ModelBay._provider`
- `src/longrun/orbit/decisions.py`: `_load`, `_save`, `DecisionQueue`, `DecisionQueue.__init__`, `DecisionQueue._dismissed`, `DecisionQueue.queue`, `DecisionQueue.resolve`, `DecisionQueue._dismiss`
- `src/longrun/orbit/orchestrator.py`: `_server`, `Orchestrator`, `Orchestrator.__init__`, `Orchestrator.dispatch`, `Orchestrator._start`, `Orchestrator._start._run`, `Orchestrator._trim`, `Orchestrator.jobs`, `Orchestrator.job`
- `src/longrun/orbit/registry.py`: `_server`, `_prompt_chars`, `_agent_id`, `SessionRegistry`, `SessionRegistry.list`, `SessionRegistry._active`, `SessionRegistry.create`
- `src/longrun/orbit/web/orbit.html`

**src/longrun/orchestrate** (13 files, 227 symbols):

- `src/longrun/orchestrate/__init__.py`
- `src/longrun/orchestrate/doc_keeper.py`: `root`, `cron`, `registered`, `ensure`, `refusal_for`
- `src/longrun/orchestrate/handoff_policy.py`: `allowed`, `_fallback_hops`, `budget_ok`, `validate_payload`, `scoped_forward`, `admit`
- `src/longrun/orchestrate/job_overlay.py`: `_roster_cached`, `_attempt_fresh`, `live_overlay`
- `src/longrun/orchestrate/job_retention.py`: `_jobs`, `retention_days`, `crew_alive`, `prune`
- `src/longrun/orchestrate/jobcost.py`: `record`, `_rows`, `aggregate`, `record_feedback`, `feedback_for`
- `src/longrun/orchestrate/jobs.py`: `_drain_requested`, `_bridge_trace`, `config`, `handoff_policy_config`, `org_agents`, `_load`, `_save`, `kv_section`, `kv_put`, `clear_coordinator`, `_norm_jid`, `_srv`, `_report_jobs`, `handoff_state`, `record_handoff`, `record_handoff._fn`, `handoff_status`, `_error_turn`, `_fatal_turn`, `_error_reason`, `subjob_id`, `plan_subjobs`, `subjob_num`, `subjob_path`, `subjob_depth`, `subjob_children`, `latest_plan_nodes`, `parse_plan_deps`, `merge_deps`, `normalize_deps`, `normalize_deps._add`, `_clean_labels`, `_clean_priority`, `_clean_comment`, `parse_status`, `open_steps`, `job_retries`, `readable_text`, `aim_of`, `_normalize_aim`, `readable_job`, `render_delegated_result`, `JobRegistry`, `JobRegistry.list`, `JobRegistry.get`, `JobRegistry.read`, `JobRegistry.delete`, `JobRegistry._scrub_blocker`, `JobRegistry.scrub_agent`, `JobRegistry.create`, `JobRegistry.update`, `JobRegistry.add_comment`, `JobRegistry._clean_blockers`, `JobRegistry._blockers_state`, `JobRegistry._update`, `JobRegistry.dispatch`, `JobRegistry._release`, `JobRegistry._live_sessions`, `JobRegistry.subjob_todos`, `JobRegistry._subjob_writes`, `JobRegistry.write_overlaps`, `JobRegistry.products`, `JobRegistry.detail`, `JobRegistry.reconcile`, `JobRegistry.wake`, `JobRegistry._sessions`, `JobRegistry._scope_graph`, `JobRegistry._assignment_for`, `JobRegistry._best_reply`, `JobRegistry._close_open_todos`, `JobRegistry._run_agent`, `JobRegistry._note_cost`, `JobRegistry._propagate_feedback`, `JobRegistry._turn_tail`, `JobRegistry._run`, `JobRegistry._run._merge_subs`, `JobRegistry._notify`, `JobRegistry._notice_text`, `JobRegistry._notice_text._clip`, `JobRegistry._results_payload`, `JobRegistry._session_of`, `JobRegistry._schedule`, `JobRegistry._schedule._sub_of`, `JobRegistry._schedule._fail`, `JobRegistry._parallel_cap`, `JobRegistry._ancestry`, `JobRegistry._upstream_results`, `JobRegistry._delegation_msg`, `JobRegistry._announce_delegation`, `JobRegistry._seed_coordinator_plan`, `JobRegistry._sub_update`, `JobRegistry._sub_update._fn`, `JobRegistry._coord_session`, `JobRegistry._log_escalation`, `JobRegistry._one`, `JobRegistry._one_impl`
- `src/longrun/orchestrate/orchestration.py`: `_json`, `_is`, `_aid_of`, `member_aid`, `_member_row`, `_team_payload`, `_bulk_apply`, `no_team_sessions`, `_bulk_delete_sessions`, `_team_bulk`, `_teams`, `handle`
- `src/longrun/orchestrate/receipts.py`: `_raw_subjob`, `subjob_state`, `subjob_snapshot`, `apply_transition`, `subjob_transition`, `subjob_transition._fn`, `_pid_alive`, `claim_delivery`, `delivery_receipt`, `receipt_is_live`, `subjob_is_open`, `claim_delivery_once`, `release_delivery`, `turn_parked`, `_parked_reply`, `boot_parked_subjobs`, `open_rows_kept`, `merge_plan_subjobs`, `watch_parked_subjob`, `subjob_units`
- `src/longrun/orchestrate/roles.py`: `roles_dir`, `key`, `path_for`, `read`, `_announce`, `write`, `restore_default`, `delete`
- `src/longrun/orchestrate/routines.py`: `aim_of`, `run_in_resident`, `readable_routine`, `_cron_field`, `parse_cron`, `_cron_day_ok`, `cron_next`, `_load`, `_save`, `run_agent`, `_enabled_arg`, `_canonical_agent`, `RoutineRegistry`, `RoutineRegistry.list`, `RoutineRegistry.get`, `RoutineRegistry._next_run`, `RoutineRegistry.create`, `RoutineRegistry.update`, `RoutineRegistry.delete_for_agent`, `RoutineRegistry.delete`, `RoutineRegistry.set_enabled`, `RoutineRegistry.due`, `RoutineRegistry._mark`, `RoutineRegistry._reschedule`, `RoutineRegistry._session_of`, `RoutineRegistry.tick`, `RoutineRegistry._fire`, `RoutineRegistry.run_now`, `_report`, `_publish_routine`, `start_scheduler`, `start_scheduler.loop`, `stop_scheduler`
- `src/longrun/orchestrate/scan.py`: `_operator_lines`, `_prompt`, `_candidates`, `_clamp_every`, `scan_sessions`, `scan_sessions.call`
- `src/longrun/orchestrate/teams.py`: `symbol_for_name`, `palette`, `choose_icon`, `_config_team_models`, `local_slots`, `_providers`, `machine_of`, `_default_machine`, `_load`, `_save`, `_announce`, `TeamRegistry`, `TeamRegistry.list`, `TeamRegistry.get`, `TeamRegistry._find`, `TeamRegistry.create`, `TeamRegistry.update`, `TeamRegistry.delete`, `TeamRegistry._note_membership`, `TeamRegistry._note_memberships`, `TeamRegistry.add_member`, `TeamRegistry.remove_member`, `TeamRegistry.set_members`, `TeamRegistry._missing`, `TeamRegistry.members_of`, `TeamRegistry.teams_of`, `TeamRegistry.local_conflict`, `TeamRegistry.assign_models`, `TeamRegistry.drop_agent`

**src/longrun/plan** (20 files, 301 symbols):

- `src/longrun/plan/__init__.py`
- `src/longrun/plan/artifacts.py`: `_mtime`, `_filled_span`, `_workbook_facts`, `_csv_facts`, `_pdf_facts`, `_text_facts`, `_xlsx_text`, `_pdf_text`, `_ooxml_text`, `deliverable_text`, `facts`, `inventory`, `inputs`, `_cite_text`, `_is_registered_tool`, `_registered_tool_cached`, `_registered_tool_cached_impl`, `_exists_under_data_dir`, `dangling_citations`, `_stem`, `coverage`, `_coverage_bits`, `_coverage_line`, `_line`, `_line._sheet_cell`, `delegation_request`, `_artifact_negated`, `_negation_override`, `names_artifact`, `nothing_written`, `target_dir`, `_location_gaps`, `_named_gaps`, `_request_gaps`, `gaps`, `review`
- `src/longrun/plan/bestofn.py`: `sample_params`, `cfg`, `n_of`, `spend_extra`, `choose`, `_score`
- `src/longrun/plan/canary.py`: `evaluate`
- `src/longrun/plan/commitment.py`: `_succ`, `descendants`, `damaged`, `depth`, `pairs`, `revalidation_cost`, `chains`, `chains.find`, `switch_point`, `decide`, `worth_diagnosis`
- `src/longrun/plan/difficulty.py`: `cfg`, `score`, `estimate`, `n_for`, `rounds_for`
- `src/longrun/plan/docs.py`: `_config_path`, `load_config`, `_session`, `_workspace`, `_root`, `docs_root`, `plan_dir`, `spec_dir`, `config_view`, `slug`, `_title`, `_doc_name`, `_steps_from`, `_bounded_write`, `_unique_plan_path`, `_unique_folder`, `_sweep_tmp`, `_context`, `_record`, `_policy`, `_decide_by_policy`, `_generate_plan_doc`, `_generate_spec_docs`, `_now`, `_turn_active`, `_refuse_if_busy`, `_Generating`, `_Generating.__init__`, `_Generating.__enter__`, `_Generating.__exit__`, `create_plan`, `create_spec`, `_safe_rel`, `status`, `_decide`, `approve`, `implement`, `reject`, `unlock`
- `src/longrun/plan/done_contract.py`: `_section`, `status`, `_norm_acceptance`, `_norm_turn_verify`, `_norm_keepgoing`, `_derive_done`, `assemble`, `done`
- `src/longrun/plan/goal.py`: `_dir`, `_safe`, `path`, `load`, `save`, `_sync_graph`, `can_start`, `start`, `pause`, `resume`, `edit`, `complete`, `delete`, `progress`, `verify_config`, `_workspace_of`, `_path_candidate`, `_check_artifacts`, `_check_acceptance`, `_cited_paths`, `_judge_file_inventory`, `_check_judge`, `verify`, `continue_after_verification`, `_effective_status`, `is_visible`, `settle`, `_plan_changed_after`, `status`
- `src/longrun/plan/heldout.py`: `dir`, `require_enabled`, `manifest_path`, `load_manifest`, `_sha256`, `integrity`, `run`, `parse_cases`, `canary_verdict`, `_declared_canary`, `gate`, `pin`, `install`
- `src/longrun/plan/judge.py`: `ask_json`
- `src/longrun/plan/keepgoing.py`: `cfg`, `hitl_gate`, `state_hash`, `tool_hash`, `decide`
- `src/longrun/plan/prm.py`: `_norm_args`, `_sig`, `evaluate`, `feedback_text`, `_extract_json_obj`, `rank_text`, `rank`
- `src/longrun/plan/procedure.py`: `Procedure`, `Procedure.__init__`, `Procedure.admit_tool`, `Procedure.record`, `Procedure.transition`, `Procedure.end_turn`, `Procedure.frame`, `Procedure.save`, `Procedure.resume`, `Procedure._atomic`, `Procedure._seen`, `replay`
- `src/longrun/plan/remains_loop.py`: `is_continuation_message`, `has_block`, `_int`, `config`, `_clean`, `_heading_value`, `_is_empty_body`, `parse_remains`, `message`, `_store`, `rounds`, `bump`, `reset`, `_register_dir`, `_register_closed`, `_ancestor_state`, `_clause_resolved`, `is_probe_session`, `_catalog_vision_refs`, `_vision_present`, `capability_moot`, `resolve_items`, `decide`
- `src/longrun/plan/remains_reconcile.py`: `_branch_token_re`, `_head`, `_nonzero_exit`, `_cause`, `_excerpt`, `observed_failures`, `_reflected`, `_names_branch`, `note_scan_failure`, `scan_failures`, `unmerged_branch_items`, `reconcile`, `turn_failures`
- `src/longrun/plan/stopping.py`: `_args`, `_tool`, `_passed`, `_is_verification`, `_is_write`, `rule_text`, `analyze`
- `src/longrun/plan/taskgraph.py`: `normalize_status`, `_publish`, `path`, `_address`, `load`, `save`, `heal_split_graphs`, `ensure`, `reset`, `begin_plan`, `drop_plan`, `drop_old_plans`, `carry_node`, `_key_of`, `files_for_session`, `sweep_orphans`, `plan_nodes`, `render_todos`, `open_nodes`, `note_turn_end`, `carry_line`, `all_done`, `goal_complete`, `counts`, `public`, `_next_id`, `_norm_sources`, `_evidence_entry`, `current_evidence`, `has_evidence`, `_has_observed`, `touched_paths`, `note_mutation_current`, `note_mutation`, `needs_closeout_proof`, `add_node`, `find`, `_is_vague_reason`, `update_node`, `record_delegation`, `clear_delegation`, `complete_node`, `cancel_node`, `claim_only_nodes`, `audit_node`, `apply_write_todos`, `_norm_label`, `supersede_open`, `release_doing`, `enforce_single_doing`, `finalize`, `iter_json_objects`, `parse_todos`, `_TodoStream`, `_TodoStream.__init__`, `_TodoStream._emit`, `_TodoStream._consume`, `_TodoStream._dedupe`, `_TodoStream.feed`, `_TodoStream.flush`, `_missing`, `generate_from_model`, `generate_from_model.on_delta`, `replan_from_model`, `replan_from_model.on_delta`, `map_action`
- `src/longrun/plan/turn_verify.py`: `config`, `_prompt`, `verify_turn`, `_candidates`
- `src/longrun/plan/verify.py`: `reset_closeout_memo`, `cfg`, `is_active`, `in_scope`, `should_verify`, `restore`, `syntax_gate`, `resolve_command`, `failure_report`, `run_check`, `touches_tests`, `_diagnostic_errors`, `_node_first_path`, `closeout_gate`, `verify`

**src/longrun/research** (4 files, 18 symbols):

- `src/longrun/research/__init__.py`: `__getattr__`
- `src/longrun/research/executor.py`
- `src/longrun/research/research.py`: `_catalogue_headers`, `_default_llm`, `make_plan`, `run`, `run._emit`, `status`
- `src/longrun/research/researchcfg.py`: `provider_models`, `all_models`, `all_models._add`, `find`, `active_model`, `set_active`, `load_config`, `save_config`, `depth_budget`, `search_providers`, `resolve`

**src/longrun/tools** (36 files, 618 symbols):

- `src/longrun/tools/__init__.py`
- `src/longrun/tools/approval_review.py`: `build_package`, `_bounded`, `validate_decision`, `checkpoint`, `restore`, `needs_gate`
- `src/longrun/tools/approvals.py`: `_max_records`, `_pending_ttl_secs`, `_is_suspended`, `_pending_deadline`, `_expire_one`, `expire_stale`, `_trim`, `_note_trim`, `_load`, `_persist`, `_summarize`, `_digest`, `create`, `consume`, `get`, `list_all`, `stats`, `_fatigue`, `_fatigue._median`, `_clip_reason`, `_improvement_view`, `_improvement_records`, `_session_titles`, `unified_bundle`, `list_unified`, `_doc_stamp`, `_document_records`, `_document_row`, `stats_unified`, `get_any`, `decide_any`, `decide`, `record_outcome`, `audit_records`, `delete`, `clear`, `clear.victim`, `wait`
- `src/longrun/tools/bgjobs.py`: `_path`, `_meta_path`, `_write_meta`, `_read_meta`, `_pid_alive`, `_durable_status`, `_prune`, `start`, `_exit_of`, `_watch`, `_finish`, `_turn_active`, `_persist`, `_notice`, `describe`, `announce`, `status`, `read`, `stop`, `stop_for_session`, `action`, `listing`, `_tail`
- `src/longrun/tools/curation.py`: `archive_root`, `_archive_path`, `newest_session`, `_note_text`, `apply_batch`, `recover`, `curated`, `handle`
- `src/longrun/tools/devices.py`: `_config_path`, `_local_path`, `load_config`, `list_devices`, `_device`, `_ssh_bin`, `_run`, `run_action`
- `src/longrun/tools/diag.py`: `_safe`, `_meminfo`, `_loadavg`, `_disk`, `_gpu`, `_port_open`, `_service`, `health`, `log_tail`, `_journal_summary`, `timeline`, `context`, `_gate_of`, `_is_answer`, `harness_trace`, `settings_report`, `_deny_for`, `_immutable_marker`, `_tool_hint`, `_harness_action_answer`, `tools_report`, `tools_report._tier`, `tools_report._rank`, `search_all`, `search_all._add`, `namespaces`, `_example_args`, `_example`
- `src/longrun/tools/edits.py`: `_dir`, `key_file`, `_load`, `_save`, `_counts`, `record`, `entries`, `drop_after`, `_disk_state`, `summary`, `_lines`, `rows`, `_canonical_path`, `_is_absolute_path`, `_fold`, `_recorded_totals`, `_render_rows`, `diff`, `undo`, `approve`, `clear`, `_artifact_limit`, `kind_of`, `_journal_keys`, `artifacts`, `_under`, `_dir_walkable`, `_files_walkable`, `_provenance`, `_scan_root`, `_count_kinds`, `workspace_artifacts`, `workspaces_artifacts`
- `src/longrun/tools/hooks.py`: `_read_hooks`, `load`, `_fire`, `_match`, `run`
- `src/longrun/tools/matrix_guard.py`: `roots`, `ensure_layout`, `is_matrix_writable`, `is_nucleous_path`, `is_watchdog_locked`, `_is_watchdog_ancestor`, `_watchdog_deny`, `_contains_nucleous`, `nucleous_write_unlocked`, `check_write_allowed`, `_store_targets`, `_is_store`, `_fold_path`, `check_python_write`, `check_python_write._resolve_literal`, `check_python_write._deny`, `check_python_write._is_nucleous`, `check_python_write._deny_store`, `check_python_write._refuse`, `_split_redirects`, `_backticks_as_subshell`, `_shell_tokens`, `_resolve_target`, `_segment_link_sources`, `_extract_output_dirs`, `_segment_writes`, `_inline_python_codes`, `_inline_shell_codes`, `_scan_line`, `check_shell_command`, `run_nucleous_guarded`
- `src/longrun/tools/permission_mode.py`: `resolve`, `from_config`
- `src/longrun/tools/registry.py`: `scoped_config`, `_build_canonical_schemas`, `_NamespacedSchemasDict`, `_NamespacedSchemasDict.__init__`, `_NamespacedSchemasDict.__getitem__`, `_NamespacedSchemasDict.get`, `_NamespacedSchemasDict.__contains__`, `_provider_namespaces`, `effect_row`, `tool_record`, `canonical_name`, `_is_known_tool`, `_truthy`, `subtool_gate`, `_raw_signature`, `_load_raw`, `_merge_into`, `_merged`, `load_config`, `section_config`, `output_language`, `is_auto_language`, `overlay_status`, `_parse_overlay_file`, `_heal_overlay`, `_load_overlay`, `_diff_overlay`, `shipped_tools`, `shipped_tool`, `_mirror_overlay`, `_write_overlay`, `save_config`, `_sanitize_policy_regexes`, `effective_list`, `deny_add_inversion`, `allow_add_hard_deny_cite`, `delta_error`, `apply_delta`, `delta_impact`, `_impact_summary`, `forget_tool_policies`, `workspace_dir`, `_external_tools`, `_matrix_tools`, `_promoted_tools`, `promoted_tools`, `static_known_tool`, `tool_names`, `local_schema`, `known_tool_name`, `orphan_policies`, `_access_class`, `resolved_schema`, `tool_spec`, `_sample_of`, `_hits`, `note_rule_hit`, `_proof_resolves`, `policy_report`, `footprint`, `rate_consume`, `rate_reset`, `_arg_matches`, `argument_filter_hit`, `plan_denies`, `session_plan_locked`, `_wire_tool_name`, `canonical_tool_name`, `trim_description`, `openai_tools`, `catalog`, `tool_subject`, `_quote_open`, `_deny_text`, `deny_subject`, `_host_exec`, `_path_reader`, `_deny_patterns`, `deny_hit`, `deny_parts`, `match_patterns`, `_neutralise_harmless_redirects`, `_deny_match`, `_is_system`, `invalidate_session_trust`, `_session_full`, `approvals_full`, `invalidate_session_worktree`, `_session_worktree`, `session_worktree`, `_resolve_any`, `_shell_paths`, `touches_outside`, `_standing_suspended`, `readonly_action`, `_policy_patterns_compile`, `_suspend`, `context_has_untrusted`, `in_scope`, `classify`, `resolve_path`
- `src/longrun/tools/sandbox.py`: `trust_profile`, `_read_capped`, `running`, `_kill`, `cancel`, `cancel_run`, `_wait_bounded`, `_run_tracked`, `run_probe`, `_probe_docker`, `_probe_bwrap`, `_probe_nsjail`, `probe`, `invalidate_probe`, `workspace_for`, `_whole_run_argv`, `reserve_whole_run`, `_image_volumes`, `run_whole`, `_docker_argv`, `_bwrap_argv`, `run`
- `src/longrun/tools/sandbox_escape.py`: `scan`, `redact`, `evidence_record`
- `src/longrun/tools/term.py`: `_cap_output`, `_shell_argv`, `_kind`, `_env_passthrough`, `_quote_path`, `Shell`, `Shell.__init__`, `Shell._emit`, `Shell._reader`, `Shell._payload`, `Shell._write`, `Shell.with_cwd`, `Shell._claim`, `Shell.run`, `Shell.run_capture`, `Shell.poll`, `Shell.tail`, `Shell.kill`, `Shell.interrupt`, `_reap_locked`, `get`, `peek`, `reset`, `_child_pids`, `_signal_children`, `_interrupt_child`, `_kill_children`, `status`, `interrupt_session`
- `src/longrun/tools/tools.py`: `_missing_brief_paths`, `_idem_path`, `_idem_read`, `_idem_lookup`, `_idem_store`, `_truncate`, `_host_allowed`, `_CheckedRedirect`, `_CheckedRedirect.__init__`, `_CheckedRedirect.redirect_request`, `_opener`, `_session_trust`, `_shell_terminal`, `_status_hint`, `_rewrite_read_tokens`, `_rewrite_read_grep`, `_rewrite_read_command`, `_maybe_rewrite_read`, `_shell_hinted`, `_looks_like_wait_poll`, `_bare_json_object_command`, `_shell`, `_shell._cap_hint`, `_shell._stream`, `_python_workspace`, `_python`, `_python._run_snippet`, `_process`, `human_question_problem`, `_human`, `_glob`, `_int_or_none`, `_line_view`, `_file_stamp`, `_remember_read`, `_stale_refusal`, `_edit_rows`, `_edit_window`, `_heal_search`, `_apply_edits`, `_nearby_names`, `_missing_path_hint`, `_read_continuation`, `_byte_continuation`, `_is_image_read`, `_fs_read`, `_fs_read._window`, `_journal`, `_edit_ref`, `_with_edit`, `_verify_edit`, `_fs_write`, `_fs_edit`, `_git`, `_git_structured`, `_git_structured._fence`, `_git_structured._i`, `_git_structured._b`, `_git_structured._tri`, `http_route`, `_http_fetch`, `_http`, `_browser`, `_secret`, `_strip_html`, `_public_host`, `_web_ids`, `_web_host`, `_web_norm_url`, `_web_opts`, `_web_opts._int`, `_web_opts._domains`, `_web_domain_ops`, `_search_tavily`, `_search_brave`, `_search_duckduckgo`, `_parse_bing_rss`, `_search_bing`, `web_search`, `_web_search_many`, `_web_data`, `_raw_alternative`, `_same_target`, `_reader_source`, `_web_page`, `_web_fetch`, `_web`, `_web_deep_search`, `_web_open`, `_web_search_call`, `_skills`, `self_tool`, `_memory_match_ids`, `set_write_provenance`, `write_provenance`, `_context_apply`, `_context_recall`, `_context_grep`, `_context_count`, `_context_recover`, `_context_list`, `_memory_integrity`, `_memory`, `_diff`, `_improve`, `_improve._pub`, `_improve._inside_proposals`, `_improve_backlog`, `_reconcile`, `_hms`, `_render_transcript`, `_session_id`, `_may_message`, `_may_manage`, `_compact_now`, `_ledger_text`, `_sessions`, `_chapters`, `_context`, `_index`, `_knowledge`, `_harness_status`, `_harness_graph`, `_harness_docsguard`, `_harness_health`, `_harness`, `_evolve`, `_matrix`, `_gated_tool`, `_agent_record`, `_workspace`, `_workspace._err`, `_docs_tool`, `normalize_args`, `_unwrap_nested_args`, `_unwrap_nested_args.absent`, `_required_names`, `_missing_required`, `_empty_required`, `_missing_any_of`, `_schema_shape`, `_repair_arg_names`, `_schema_props`, `_shape_notes`, `_result_is_empty`, `_window_label`, `_missing_args_reply`, `_tool_failure`, `_ensure_failure`, `_dispatch_execute_raw`, `_verdict_exit_code`, `_dispatch_execute`, `secret_values`, `secret_values._take`, `scrub_text`, `_scrub_result_secrets`, `_scrub_result_secrets._walk`, `execute`, `observation`
- `src/longrun/tools/promoted/__init__.py`
- `src/longrun/tools/promoted/_patterns.py`: `parse_keys`, `row_matches`, `filter_rows`
- `src/longrun/tools/promoted/agentcall.py`: `_peer_wait_event`, `_reject`, `_peer_depth`, `_agentcall_keys_file`, `_agentcall_keys_store`, `_agentcall_job_of_key`, `_clear_coordinator`, `_launch`, `_resolve_delegate`, `_steer`, `_read`, `_wait`, `_stop`, `execute`
- `src/longrun/tools/promoted/artifacts.py`: `_key_ok`, `execute`
- `src/longrun/tools/promoted/chatroom.py`: `_resolve_targets`, `_reject`, `_wait_secs`, `execute`
- `src/longrun/tools/promoted/commands.py`: `execute`
- `src/longrun/tools/promoted/connectors.py`: `execute`
- `src/longrun/tools/promoted/cost.py`: `_resolve`, `_tail`, `_status`, `_reset`, `execute`
- `src/longrun/tools/promoted/diskrot.py`: `_walk_junk`, `_fmt`, `execute`
- `src/longrun/tools/promoted/graph.py`: `graph_dir`, `_graph_path`, `save_graph`, `load_graph`, `list_graphs`, `_reject`, `_norm_edge`, `_cycle`, `_resolve_role`, `validate`, `_plan`, `_status`, `_cancel`, `_spawn_node`, `_dedicated_worktree`, `_start`, `_dispatch`, `_agentcall`, `_cleanup`, `_add_edge`, `_add_job`, `execute`
- `src/longrun/tools/promoted/grep.py`: `execute`, `execute._scan_file`
- `src/longrun/tools/promoted/image.py`: `execute`
- `src/longrun/tools/promoted/market.py`: `_sum`, `_compact`, `execute`
- `src/longrun/tools/promoted/ruleaudit.py`: `_repo_root`, `_rules_dir`, `_norm`, `_marker_of`, `_load_rules`, `_sub_list`, `_sub_scan`, `execute`
- `src/longrun/tools/promoted/skilltemp.py`: `_run`, `_safe_name`, `_inside_tmp`, `_find_installed`, `_temp_add`, `_temp_clean`, `_temp_list`, `_strip_ansi`, `_installs_int`, `_query_tokens`, `_annotate`, `_pick_recommended`, `_temp_find`, `_skill_md_problem`, `_existing_categories`, `_temp_promote`, `execute`
- `src/longrun/tools/promoted/sysprobe.py`: `_cpu`, `_mem`, `_disk`, `_runtime`, `execute`
- `src/longrun/tools/promoted/test.py`: `_repo_root`, `_tests_dir`, `_under`, `_find_test`, `_timeout`, `_isolated_env`, `_run`, `_tail`, `_reason_from_output`, `_parse_gate`, `run_battery`, `_run_selected`, `run_one`, `execute`
- `src/longrun/tools/promoted/toolcontract.py`: `_empty_findings`, `_as_mapping`, `_alias_keys`, `_canonical`, `_unwrap`, `_declared`, `_signature`, `_audit_registry`, `_load_runtime`, `_as_bool`, `_select`, `audit`, `execute`
- `src/longrun/tools/promoted/webhooks.py`: `_hook_line`, `execute`
- `src/longrun/tools/promoted/webui.py`: `publish_reload`, `execute`

**src/longrun/util** (25 files, 484 symbols):

- `src/longrun/util/__init__.py`
- `src/longrun/util/dag.py`: `waves`, `has_cycle`, `validate`, `blockers_state`, `ready`, `Graph`, `Graph.__init__`, `Graph.add_node`, `Graph.add_edge`, `Graph.nodes`, `Graph.edges`, `Graph.deps`, `Graph.statuses`, `Graph.waves`, `Graph.ready`, `Graph.has_cycle`, `Graph.census`
- `src/longrun/util/dataio.py`: `as_int`, `load_yaml`, `dump_yaml`, `read_yaml`, `json_body`
- `src/longrun/util/delivery.py`: `_idem_path`, `_idem_read`, `idem_lookup`, `idem_store`, `_register`, `_sends_write`, `_sends_load`, `_remember`, `resume`, `_watch_send`, `_start_watcher`, `_send_for_subjob`, `_load_if_missing`, `send`, `_durable_job_status`, `wait_on`, `abort`
- `src/longrun/util/evals.py`: `eval_list_tasks`, `_is_subsequence`, `eval_score`, `eval_run`
- `src/longrun/util/fswrite.py`: `_existing_mode`, `_fail_back`, `restore_bak`, `_quarantine_corrupt`, `read_json`, `read_registry`, `retract_seq`, `free_number`, `write_json`, `write_text`, `safe_id`, `path_under`, `guard_new_root_write`, `_at_git_root`
- `src/longrun/util/improve.py`: `_ledger_canon`, `_ledger_hash`, `_ledger_lock`, `_ledger_rows`, `_ledger_text`, `_write_atomic`, `_ledger_head`, `_chain`, `_capability_path`, `_capability_rows`, `record_capability`, `measure`, `capability_status`, `_capability_note`, `ledger_add`, `_ledger_fail`, `verify_ledger`, `repair_ledger`, `ledger_tail`, `approval_kind`, `_digest_map`, `harness_stamp`, `memory_artifacts`, `_artifact_items`, `_evidence`, `_parse_verdicts`, `single_shot`, `_review_batch`, `latest_review`, `_save_review`, `review`, `_load_applied`, `_save_applied`, `_apply_key`, `review_apply`, `_path`, `sweep_drafts`, `list_drafts`, `discard_draft`, `list_forged`, `clip`, `propose`, `get_proposal`, `list_proposals`, `_stale_reason`, `_prompt_text`, `age_days`, `pending_backlog`, `wake_pending`, `clear_decided`, `dedupe_proposals`, `diff_preview`, `abstract_draft`, `evolve_once`, `mine_once`, `_save`, `_reproduction_gate`, `prediction_of`, `_prediction_gate`, `verify_predictions`, `failure_audit`, `decide`
- `src/longrun/util/inbox.py`: `report`, `deliver`, `_typed_event`, `_admit_handoff`, `_deliver_typed`, `_mark_turn`, `_recent_turn`, `_busy`, `_queue`, `_wake_parts`, `wake_sender`, `wake_pending`, `_schedule_deferred_wake`, `_schedule_deferred_wake._run`, `_goal_payload`, `_turn`
- `src/longrun/util/meta.py`: `determine_candidate_from_config`, `sample_candidates`, `candidate_label`, `candidate_label._txt`, `candidate_label._num`, `evaluate_candidate`, `pareto_frontier`, `_load_history`, `_load_history._stamp`, `meta_run`, `status`, `propose_best`
- `src/longrun/util/osutil.py`: `_win`, `shell_path`, `shell_argv`, `popen_kwargs`, `scrubbed_env`, `kill_tree`, `service_hint`, `resolve_script`, `launcher_path`
- `src/longrun/util/paths.py`: `config_overlay_path`, `config_dir`, `_legacy_config_dir`, `_adopt_legacy_config`, `config_file`, `read_config`, `platform_home`, `configured_home`, `resolve_home`, `_legacy_home_data`, `_pick_data_dir`, `registry_file`, `attach_max_bytes`, `workspace_state_dir`, `backup_dir`, `backup_file`, `backup_manifest_file`, `_backup_entries_write_manifest`, `_backup_entries_from_manifest`, `backup_entries`, `home_status`
- `src/longrun/util/provenance.py`: `sender_name`, `sender_id`, `is_operator`, `resolve_sender`, `stamp_sender`, `strip_sender`, `sender_from_text`, `sender_meta`, `escape_role_labels`, `escape_role_labels._esc`
- `src/longrun/util/residency.py`: `_row`, `_need`, `demand`, `plan`
- `src/longrun/util/runjournal.py`: `is_streaming`, `severity_of`, `_safe_sid`, `journal_path`, `_header`, `append`, `append_event`, `entries`, `read`, `errors`
- `src/longrun/util/runtree.py`: `failed`, `steps`, `onset`, `_verdict`, `build`, `describe`
- `src/longrun/util/selection.py`: `wilson`, `overlap`, `_norm`, `select`
- `src/longrun/util/session_inbox.py`: `__getattr__`, `_max_events`, `_safe`, `path_for`, `_empty`, `_load`, `_save`, `_trim`, `append`, `events`, `pending`, `drain`, `ack`, `depth`, `forget`
- `src/longrun/util/skills_miner.py`: `cfg`, `_ngrams`, `mine`, `slug`, `_skills_root`, `skill_installed`, `draft`, `_split_note`, `scan`, `_contains`, `_near_dup`, `prune_junk`, `_history_path`, `_dispatchable`, `record`, `history`, `history_rows`, `history_split`, `history_ts`, `_uses`, `forged_usage`, `_impact_counts`, `impact`, `impact._rate`, `_rest_counts`, `_rate_row`, `skill_retention`, `skill_impact`, `installed_impact`, `retire_unused`, `retire_unused.remove`, `retire_unused_skills`, `error_class`, `failure_text`, `failure_owner`, `is_refusal`, `failure_family`, `_severity`, `retry_signal`, `severity_for`, `_since_epoch`, `_agents_index`, `_top_agents`, `session_failures`, `failure_candidates`, `_issues_from`, `_repair_md`, `_status_text`, `_stamp_status`, `_repair_evidence`, `issue_drafts`, `mine_history`, `repair_mark`, `repair_states`, `_write_json`, `_read_json`, `known_tools`, `_runner_src`, `_check_src`, `synth`, `ensure_check`, `_run_check`, `_case_command`, `_artifact_mutations`, `mutation_report`, `evaluate_cases`, `_binomial_tail`, `_promotion_bound`, `_paired_bound`, `_skill_cost`, `_installed_cost_baseline`, `_artifact_digest`, `verify`, `attribute`, `smoke_installed`, `_pattern_of`, `_archived_skill_md`, `_retired_root`, `_retire_skill`, `promote`, `_forge_slug`, `_tool_brief`, `semantic_namespace`, `_abstract_prompt`, `_norm_abstract`, `abstract`, `draft_abstract`, `_forge_body`, `_forge_test`, `forge_target`, `forge_bundle`, `forge_matrix`, `forge_from_draft`, `pipeline`
- `src/longrun/util/steering.py`: `push_steer`, `drain_steer`, `has_steer`, `pending_count`, `take_stranded`, `take_stranded_events`, `drop_log_texts`, `record_steer`, `new_steer_id`, `live_steers`, `forget_steers`, `push_abort`, `is_aborted`, `abort_reason`, `clear_abort`, `clear_stale_abort`, `_stopped_map`, `_persist_stopped`, `stopped`, `stop_meta`, `mark_stopped`, `unmark_stopped`, `reactivate`
- `src/longrun/util/stt_worker.py`: `_env_float`, `_venv_python`, `whisper_python`, `_WarmWorker`, `_WarmWorker.__init__`, `_WarmWorker.start`, `_WarmWorker._err`, `_WarmWorker.transcribe`, `_WarmWorker.stop`, `_reap_once`, `_start_reaper`, `_start_reaper.loop`, `stop`, `_get_worker`, `warm_transcribe`, `prewarm`, `prewarm._run`, `shutdown`, `_weights_file`, `_cuda_has_headroom`, `_is_cuda_sized`, `stt_worker_main`, `stt_worker_main.reply`
- `src/longrun/util/textkit.py`: `action_args`, `strip_think`, `strip_think._take`, `_escape_control_chars`, `inline_code_ranges`, `_single_quote_is_bracket`, `single_quote_ranges`, `quotation_ranges`, `mask_quotations`, `iter_json_objects`, `_scan_json_value`, `_iter_json_spans`, `_is_machine_tail`, `tail_json_spans`, `json_value_end`, `extract_action_json`, `strip_invisible`, `is_dsml`, `is_tool_markup`, `redact_dsml`, `extract_json`, `markup_text`, `_written_in`, `placeholder_reason`, `message_placeholder_reason`
- `src/longrun/util/tracing.py`: `count_tokens`, `set_real_tokens`, `real_prompt_tokens`, `real_cached_tokens`, `forget_real_tokens`, `file_digest`, `git_revision`, `git_dirty`, `_config_digests`, `config_digests`, `build_manifest`, `_runs_dir`, `_safe_name`, `manifest_path`, `write_manifest`, `read_manifest`, `_prompt_digest`, `RunTrace`, `RunTrace.__init__`, `RunTrace.semconv`, `RunTrace.span`, `RunTrace.llm_call`, `RunTrace.finish`, `RunTrace.summary`, `get_run_trace`, `runs_summary`, `reconcile_orphans`, `run_ids_for_session`, `mark_resumed`
- `src/longrun/util/tts_voices.py`: `_safe`, `_search_roots`, `discover_packs`, `discover_packs._go`, `_prettify`, `engine_available`, `engine_available._go`, `xtts_available`, `xtts_available._go`, `list_voices`, `list_voices._go`, `_pack`, `guess_lang`, `voices_for_lang`, `_build`, `synthesise`, `synthesise._go`
- `src/longrun/util/tts_worker.py`: `_env_float`, `_wav_info`, `xtts_python`, `available`, `_WarmWorker`, `_WarmWorker.__init__`, `_WarmWorker.start`, `_WarmWorker._err`, `_WarmWorker.speak`, `_WarmWorker.stop`, `_reap_once`, `_start_reaper`, `_start_reaper.loop`, `stop`, `shutdown`, `_get_worker`, `_language`, `synthesise`, `prewarm`, `prewarm._run`, `tts_worker_main`, `tts_worker_main.reply`
- `src/longrun/util/voice.py`: `resolve_bin`, `cuda_available`, `_whisper_python`, `_stt_read_yaml`, `stt_config`, `configured_model_name`, `reply_voice`, `xtts_python`, `tts_engine`, `_reply_engine`, `_synth_xtts`, `voice_reply`, `whisper_models`, `_model_file`, `default_model_name`, `resolve_model`, `_whisper_model_arg`, `_whisper_style`, `_tts_status`, `voice_status`, `_detect_lang`, `resolve_language`, `_wav_is_silent`, `voice_stt`, `voice_tts`

**src/longrun/watchdog.py** (1 files, 13 symbols):

- `src/longrun/watchdog.py`: `log`, `_run`, `_git`, `head_sha`, `commit_time`, `_parse_systemd_ts`, `start_epoch`, `healthy`, `_one_failure_cycle`, `failed_unit_output`, `_broken_worktree`, `write_failed_record`, `main`

**tests** (2229 files, 7132 symbols):

- `tests/badge_sync.py`: `_sh_list`, `count_tests`, `sync`, `main`
- `tests/battery.sh`: `_battery_reuse_try`, `_live_hash`, `_is_quarantined`, `_isolated_py`, `_run_one`
- `tests/battery_live.sh`: `log`, `check`, `want`, `need_server`, `forge`
- `tests/battery_reuse.py`: `parse_summary`, `find_reusable`, `main`
- `tests/conftest.py`
- `tests/mega_test.sh`
- `tests/acceptance/000af65f041a_mobile_theme_goal.py`: `_read_spa`, `_spa_tmp`, `_read`, `check`
- `tests/acceptance/000db45e6e75_paused_goal_resumes_with_verification_message.py`: `check`
- `tests/acceptance/004453b094d9_token_lan_gate.py`: `check`
- `tests/acceptance/0073f169d37d_run_loop_shell.py`: `check`
- `tests/acceptance/00a433fdfb94_harness_record.py`: `check`, `_write`
- `tests/acceptance/00fc49d75eee_transcript_memory_audit_privacy.py`: `check`, `kinds`
- `tests/acceptance/0100ea09abba_terminal_tab_close.py`: `_read_spa`, `_spa_tmp`, `check`, `block`
- `tests/acceptance/010d2f50b2f9_diff_window_phone_fullscreen.py`: `_read_spa`, `_spa_tmp`, `check`, `body_of`
- `tests/acceptance/01666a0748be_preship_gate_blocks_ship_on_a_red_required_step_and_passes_only_with_an_independent_review.py`: `check`, `base`
- `tests/acceptance/017acddc9c2d_onboard_setup_clarity.py`: `check`, `read`, `_read_spa`
- `tests/acceptance/017fcfa45024_orgfold_scope_per_group_fold_does_not_hide_other_groups.py`: `check`, `_read`, `_extract_fn`, `_skip`
- `tests/acceptance/018820505fbe_git_notes_record_why_a_branch_stays_unmerged_and_every_agent_can_read_them.py`: `check`, `g`
- `tests/acceptance/019b6c97af12_edit_integrity.py`: `_fake_spec`, `check`, `_read_bytes`
- `tests/acceptance/01a7e757c467_selfevolve_e2e.py`: `check`, `_ledger`, `_cand`, `_cfg3`
- `tests/acceptance/01b7cc681c36_product_only_commits.py`: `check`, `_git`, `main`
- `tests/acceptance/01c580fa2868_agent_identity.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/01e1125f766f_mandatory_core_skills_are_references_not_embedded_bodies.py`: `check`, `read`
- `tests/acceptance/01f7b1fdd8be_evolve_merge_syncs_the_architecture_inventory_into_the_merge_commit.py`: `check`, `_git`, `_write`, `_mk_repo`, `_branch`, `_add_pin`, `_env`, `_head`, `_clean`, `_merge_head`, `_show`
- `tests/acceptance/0234325980f6_matrix_bundle_end_to_end.py`: `check`, `configure`, `policy`, `modules`, `_pipe`
- `tests/acceptance/026089a4080d_operator_memory_store_supersede_and_boot_context_block.py`: `check`
- `tests/acceptance/02640d43a46b_a_turn_never_stops_when_the_same_tool_fails_with_the_same_error_signature_past_the_failed_repeat_cap_the_chain_is_forgiven_with_the_recorded_exact_failure_and_job_create_refuses_a_duplicate_of_an_identical_created_job.py`: `_read`, `check`
- `tests/acceptance/027ba2197f6a_self_curation.py`: `check`, `_session`
- `tests/acceptance/02e3fdf6cdcd_a_re_minted_crossing_declares_repeat_of_the_closed_entry_it_outlived.py`: `check`, `_mint`
- `tests/acceptance/02f70e92c1ae_embedding_costs.py`: `_read_spa`, `_spa_tmp`, `check`, `_fake_embed_with_meta`
- `tests/acceptance/030716dcce65_rail_and_composer_context_ring_one_band_one_live_number.py`: `check`, `_read_spa`, `function_body`, `stamp`, `row`
- `tests/acceptance/03339b1fe8db_a_suspended_pending_approval_expires_and_the_inbox_shows_its_age.py`: `check`
- `tests/acceptance/0342ea510974_plan_density_and_sheet_close.py`: `check`, `src`
- `tests/acceptance/03610ea643e2_context_breakdown_stacks_on_narrow_screens_without_horizontal_overflow.py`: `check`, `_read`, `_media_block`
- `tests/acceptance/038cef649d07_an_empty_agentcall_wait_is_taught_its_one_of_payload_and_the_verifier_verdict_row_is_never_a_void_fold.py`: `check`
- `tests/acceptance/03c0588cb5c1_capability_ledger.py`: `check`
- `tests/acceptance/03ce9f1babcc_sidebar_new_session.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/03e8275521af_pdf_kb.py`: `_read_spa`, `_spa_tmp`, `check`, `_CollisionDigest`, `_CollisionDigest.hexdigest`
- `tests/acceptance/0400f24684c9_reference_integrity.py`: `check`
- `tests/acceptance/040da5fed219_live_choices_and_watcher_and_queue_edit.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/042bd2933c1e_retest_residues.py`: `check`, `_create`
- `tests/acceptance/04439e6a63e1_a_run_drains_its_own_typed_inbox_for_steers_and_handoffs_so_a_session_less_subagent_is_steerable.py`: `check`, `_read`
- `tests/acceptance/0475bf046b99_file_cards_heads_drag_slash.py`: `_read_spa`, `_spa_tmp`, `check`, `block`
- `tests/acceptance/048f6248e0a8_robustness.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/04ecb143e18a_skills_menu_refresh.py`: `_read_spa`, `_spa_tmp`, `check`, `_between`
- `tests/acceptance/04fbe5616e4c_compaction_combo_guard_disables_save_before_post.py`: `check`
- `tests/acceptance/051412e09831_experiment_gate_prefetch.py`: `check`, `close`
- `tests/acceptance/05246ba7bb1a_round_narration_is_emitted_once_on_the_first_batch_card_and_identical_narration_is_deduped_across_rounds.py`: `check`, `_Reg`, `_Reg.tool_names`, `_Fake`, `_Fake.normalize_tool_args`, `_Fake.gated_call`, `on_event`, `_find_func`
- `tests/acceptance/0526ca07ed50_agent_plugins_packaging_and_progressive_discovery.py`: `test_validate_plugin_and_mcp`, `test_discovery_plan_defers`, `test_validate_plugin_validates_mcp_entries`, `test_empty_skills_list_is_not_empty_wrapper`
- `tests/acceptance/0529d55d15c4_restart_keeps_dependents_blocked.py`: `check`, `_write_store`, `_job`, `_running_job`, `_blocked_job`, `_record_dispatch`
- `tests/acceptance/052d11b8d62b_compaction_tail_budget_required_continuity_is_not_optional_retention.py`: `check`, `msg`, `rec`
- `tests/acceptance/05310d847a73_dsml_tool_calls.py`: `check`
- `tests/acceptance/0576c4b4c664_market_sections.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/058093b3f0b1_the_default_agents_md_requires_a_concise_closing_verdict_and_a_proactive_inefficiency_report.py`: `check`
- `tests/acceptance/058da99c1c6b_observation_payload.py`: `check`, `body`
- `tests/acceptance/05930f892082_served_page_never_versions_type_module_scripts_so_each_app_module_instantiates_once.py`: `check`
- `tests/acceptance/059a331787b6_tool_frequency.py`: `_repo`, `check`, `_decisions`
- `tests/acceptance/059b6efccd4c_team_bulk.py`: `_read_deck`, `check`, `FakeHandler`, `FakeHandler.__init__`, `FakeHandler._send`, `call`, `mk`, `fake_compact`
- `tests/acceptance/05c3e4813cd1_subtool_policy_inheritance.py`: `check`, `overlay_tools`
- `tests/acceptance/05e2869de506_models_panel.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/0610be23463f_slash_commands.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/0640f1f3befb_tools_ls_staging_events.py`: `check`, `run_ls`, `payload`
- `tests/acceptance/06634f2d6954_say_why_and_no_announce.py`: `check`, `main`
- `tests/acceptance/06758d4d9dc2_dreaming_observational_memory_observer_reflector_condenses_dated_observations.py`: `check`
- `tests/acceptance/06799a9a0ea2_native_tool_calls.py`: `check`, `_Resp`, `_Resp.__init__`, `_Resp.readline`, `_Resp.read`, `_CM`, `_CM.__init__`, `_CM.__enter__`, `_CM.__exit__`, `_serve`, `_sse`, `_delta`, `_open`
- `tests/acceptance/0687e62e3592_attention_failed_jobs.py`: `check`, `_Reg`, `_Reg.list`, `_retry`
- `tests/acceptance/06b3d056e6cb_warmup_peer_unknown_status.py`: `check`, `_load_spy`, `_load_404`, `_roster_flip`
- `tests/acceptance/06cd718020d1_compaction_chapters.py`: `check`, `_chapters`
- `tests/acceptance/06d8a6c98bdd_evo_overlap_plan.py`: `check`, `_git`, `_write`, `_mk`
- `tests/acceptance/06e0188a53d0_compaction_provenance.py`: `check`, `_fake_stream`
- `tests/acceptance/0702f206f5a7_named_deliverable.py`: `check`, `entries`
- `tests/acceptance/0709829e92fc_registry_config_parse_memo.py`: `check`, `_counting_load`, `write_cfg`
- `tests/acceptance/073626b884c7_the_git_review_model_choice_persists_in_the_live_blob_and_orient_uses_it.py`: `check`, `read`, `fn_body`
- `tests/acceptance/07552acab8b2_observation_continuity_aborts_on_a_failed_observer_instead_of_continuing_on_a_corrupted_picture.py`: `check`
- `tests/acceptance/0774a5415e74_router_failed_model.py`: `check`
- `tests/acceptance/0781960d877f_namespaced_subtools.py`: `check`, `_fake_dispatch`, `_fake_job_status`
- `tests/acceptance/07c697f9b87d_mode_run_job_create_refuses_deps_naming_the_coordinator_j200_silent_drop_guard.py`: `check`
- `tests/acceptance/07d55ba6d4a4_context_inspector_itemizes_a_read_whose_file_is_now_missing_instead_of_folding_it_into_the_files_remainder.py`: `check`
- `tests/acceptance/07d8a8e1e197_user_commands.py`: `_read_spa`, `_spa_tmp`, `check`, `save`
- `tests/acceptance/07eaf4be40b6_restart_rule_single_home.py`: `check`
- `tests/acceptance/080d533aa273_json_tagged_action_and_turn_thread.py`: `check`, `run_turn`, `run_turn.fake_stream`
- `tests/acceptance/0810b326a71b_hitl_batch.py`: `check`
- `tests/acceptance/083a6bba8d87_no_tracked_text_file_carries_a_git_conflict_marker_so_a_botched_merge_can_never_ship_silently.py`: `check`
- `tests/acceptance/0845e63b3781_the_verifier_verdict_and_the_goal_verdict_render_as_expandable_harness_verifier_rows_in_the_chat_thread.py`: `_read_spa`, `check`
- `tests/acceptance/086174440c1a_the_single_live_session_test_is_the_one_home_of_the_orchestrator_live_proof.py`: `check`, `_read`
- `tests/acceptance/08648c157269_compaction_model_vision.py`: `_read_spa`, `_spa_tmp`, `check`, `_read`, `_fake_stream`
- `tests/acceptance/08754c896234_image_preview_optin.py`: `_read_spa`, `_spa_tmp`, `check`, `block`
- `tests/acceptance/0878325aa2ae_goal_completion.py`: `check`, `_scripted_stream`, `_DeadlineClock`, `_DeadlineClock.__init__`, `_DeadlineClock.time`, `_DeadlineClock.advance`, `_DeadlineClock.__getattr__`, `_expired_stream`, `_bestofn_stream`, `_wall_stream`
- `tests/acceptance/089911c02ddb_graph_topology.py`: `check`
- `tests/acceptance/08cada9bc22a_abort_provenance_an_abort_records_its_cause_and_the_turn_stops_naming_the_wrong_one.py`: `check`, `read`
- `tests/acceptance/08d6414aaeed_regression_remains_reopen_a_turn_closing_with_a_real_open_problem_reopens_exactly_as_today.py`: `check`, `_fake_start`
- `tests/acceptance/08e5e904e41d_abuse_hard2.py`: `check`, `find`, `spam`
- `tests/acceptance/0915828babdc_rail_rows_never_change_width_on_hover_and_breathe_slightly.py`: `check`
- `tests/acceptance/0956218d8dee_the_warm_skill_trigger_floors_each_score_on_its_own_scale.py`: `check`, `_names`, `_fake_scores`
- `tests/acceptance/0971bd6b73c2_a_branch_lifecycle_names_who_created_worked_committed_and_merged_it.py`: `check`, `read`, `GIT`
- `tests/acceptance/0986d82a856c_sequence_history_guard.py`: `check`, `shell_denied`, `fs_denied`, `py_denied`
- `tests/acceptance/099629aa7042_api_parity.py`: `check`, `_read`, `_fake`
- `tests/acceptance/09c06c601710_the_prompt_side_tool_card_carries_the_same_properties_and_required_as_the_validator_schema_for_every_tool_sent_natively.py`: `check`
- `tests/acceptance/09c53a1285a2_operator_round2.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `_read`, `check`
- `tests/acceptance/09ca5f8f0c75_session_save_merge.py`: `check`, `msg`, `fresh`
- `tests/acceptance/09f6c9caa472_agent_counterfactual.py`: `check`, `FakeSrv`, `FakeSrv.__init__`, `FakeSrv.card_by_handle`, `patch`, `restore`, `fake_gated`, `fake_run`
- `tests/acceptance/09fc8c1c3c15_tool_example_contract.py`: `check`
- `tests/acceptance/0a654d44f3b3_no_progress_causes_fixed.py`: `check`
- `tests/acceptance/0a6e07882d74_market_filters.py`: `_read_spa`, `_spa_tmp`, `check`, `fake_fetch_json`
- `tests/acceptance/0aab0441a723_spec_d_gitignore_covers_every_config_local_overlay.py`: `check`, `_ignored`, `_tracked`
- `tests/acceptance/0aab5fb1f1c0_the_regression_case_checker_freezes_a_failed_trace_into_a_replayable_case_and_marks_a_still_reproducing_failure_as_regressed.py`: `check`
- `tests/acceptance/0ac55dce1d8f_diagnostics_service_stale_auto_remediation_restarts_once_under_guards_and_re_verifies_zero_shutdown_budget_bounds_the_drain_mcp_env_files_reload_only_when_changed_sessions_endpoint_skips_resident_ensure_when_architect_already_listed.py`: `check`, `fake_restart`, `_slow_collect`
- `tests/acceptance/0acbc792f487_scm_history_actions.py`: `check`, `git`, `head`, `mk_repo`, `write`, `commit_all`, `dirty_repo`
- `tests/acceptance/0accfbeb4ce9_git_cli.py`: `check`, `Args`, `Args.__init__`, `run`, `run.fake_req`, `call_of`, `one`
- `tests/acceptance/0afc0b6d4526_subjob_run_scope.py`: `check`, `read`
- `tests/acceptance/0b3f82cfef96_the_sessions_rail_reveal_opens_the_pinned_group_when_the_active_session_is_pinned.py`: `check`
- `tests/acceptance/0b75617dbbe7_chat_draft_voice.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/0bc27291499c_git_graph_ordered_palette_and_primary_blue_with_worktree_owner.py`: `check`, `_read_spa`, `g`
- `tests/acceptance/0bfed55e4e64_resumed_turn_killed_by_a_second_restart_resumes_again_same_interruption_never_twice.py`: `check`, `_sess_with_marker`, `_run_case`
- `tests/acceptance/0c16505777a7_a_turn_closing_sloppily_cannot_lose_the_harness_observed_tool_failures.py`: `check`
- `tests/acceptance/0c32eebf40df_assign_select_search.py`: `check`, `between`
- `tests/acceptance/0c5afcd1b5e2_api_health_is_deadline_bounded_and_its_live_llm_probe_is_capped_by_runtime_config_the_diagnostics_panel_renders_a_still_computing_report_neutrally_and_never_relabels_it_invalid_and_the_dead_runtime_config_read_is_repaired.py`: `check`, `_reset_diag_cache`, `_slow`
- `tests/acceptance/0c7e987871d7_autoskill_created.py`: `check`, `_verified`
- `tests/acceptance/0ca299012ee7_team_scope.py`: `_read_deck`, `_read_spa`, `check`
- `tests/acceptance/0cab04d2c831_costs_cache_fields.py`: `check`
- `tests/acceptance/0cd3a3137219_embedder_no_download.py`: `check`, `_Fake`, `_Fake.__init__`, `_Fake.encode`, `_Boom`, `_Boom.__init__`
- `tests/acceptance/0cf9589fd46e_slash_menu_ui.py`: `_read_spa`, `_spa_tmp`, `check`, `_counting_catalog`
- `tests/acceptance/0d009a4e35ef_a_malformed_tool_args_never_kills_the_turn_it_reaches_the_gate_as_missing_arguments.py`: `check`
- `tests/acceptance/0d040769599f_sidebar_owner_truth.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/0d3d3c70c4b7_identity_migration.py`: `check`
- `tests/acceptance/0d3e70b42378_prices_refresh.py`: `_read_spa`, `_spa_tmp`, `check`, `write`, `page`
- `tests/acceptance/0d674bba680b_webhook_triage.py`: `check`, `_src`, `deliver`, `newest`, `_spy_run`, `_spy_create`
- `tests/acceptance/0d6f35b491d6_agent_turn_delivery.py`: `_read_spa`, `check`, `read`, `FakeSrv`, `FakeSrv.__init__`, `FakeSrv.get_or_create_session`, `FakeSrv.load_session`, `FakeSrv.chat_stream_gen`
- `tests/acceptance/0d93d8edee33_sandbox_ro_binds_extra_host_paths_read_only.py`: `check`, `_values`
- `tests/acceptance/0d9881b4eff2_free_threads.py`: `_read_spa`, `_spa_tmp`, `_read`, `check`, `_fn`
- `tests/acceptance/0d9d7851273d_embedding_failure_names_the_provider_reason_and_pending_vectors_are_not_fresh.py`: `check`
- `tests/acceptance/0dc02b97af8a_store_coverage_ratchet.py`: `check`
- `tests/acceptance/0dd2d7412371_the_webui_only_surfaces_marketplace_connectors_webhooks_commands_artifacts_skills_install_are_agent_runnable_tools_wired_to_the_same_backend_functions.py`: `check`
- `tests/acceptance/0e22d91aaec3_interleaved_stuck_successful_call_must_stop_same_call_repeat_not_run_to_budget.py`: `check`, `_call`, `run_turn`, `run_turn.fake_stream`, `run_turn.fake_gated`, `steers`, `stop_reason`, `obs_interleave`, `script_interleave`, `script_recover`
- `tests/acceptance/0e33646a6857_automate_scope.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/0e94f16b1653_structured_output.py`: `_repo`, `check`, `_read`
- `tests/acceptance/0ea25e6e0566_runtime_leak.py`: `check`, `read`
- `tests/acceptance/0ea65ce90053_context_accounting.py`: `check`, `obs`
- `tests/acceptance/0ebe9c9f1f83_progress_guard.py`: `check`, `_cli`, `_run_guard`
- `tests/acceptance/0eccc55cb0b0_schema_discipline_and_narration_sentence_live_in_the_system_prompt.py`: `check`
- `tests/acceptance/0ed803c81f09_acceptance_predicates.py`: `check`, `_fake_new_run`
- `tests/acceptance/0edeedd5334f_chain_exhaustion_raises_the_real_provider_error_not_the_last_candidates_reachability_probe.py`: `check`, `probe_err`, `http_err`, `stub`, `run`
- `tests/acceptance/0ee3238aad64_restart_idle_safety.py`: `check`, `_ticket`, `_write_ticket`, `_drain_call`
- `tests/acceptance/0f32a4aaf861_preview_structured_views.py`: `_read_spa`, `_spa_tmp`, `_read`, `check`
- `tests/acceptance/0f4789f0c320_taint_standing_approval.py`: `check`, `_classify`
- `tests/acceptance/0f7c701f75f1_mic_stt_fallback.py`: `_read_spa`, `_spa_tmp`, `check`, `between`
- `tests/acceptance/0fbe36a2d01b_nested_subjob_ids.py`: `check`
- `tests/acceptance/0fceb58d0ffc_team_and_agent_create_hotload_runtime_proof_and_commit_contextmenu_e2e.py`: `_spy`, `check`, `FakeHandler`, `FakeHandler.__init__`, `FakeHandler._send`
- `tests/acceptance/0feec8d3be99_gate_checkers.py`: `check`, `_cli`
- `tests/acceptance/0ffbc6d0a5b8_paired_promotion_gate.py`: `check`, `make`
- `tests/acceptance/100ee2ae6adc_session_delete_cascade.py`: `make_artifacts`, `paths`
- `tests/acceptance/10926eb49492_rules_audit.py`: `check`, `codes`
- `tests/acceptance/10cc1dda0356_refresh_env_empty_file_value_does_not_block_vault_seeding.py`: `check`
- `tests/acceptance/10e864cea77f_session_rail_and_knowledge_delete_icon_never_leak_uiicon_markup_as_literal_text.py`: `check`, `_read_spa`
- `tests/acceptance/111623df5cae_unified_search.py`: `check`, `_fake_batch`
- `tests/acceptance/1131f0262cf7_the_agent_identity_checker_issues_and_verifies_a_short_lived_audience_scoped_per_agent_credential_and_flattens_the_delegation_chain.py`: `check`, `_b64`
- `tests/acceptance/113bdcd5a692_market_ui.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/11470fa4b9b7_ui_object_truth.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/114f405e1a8c_cli_env_token.py`: `check`, `probe`, `base_env`
- `tests/acceptance/116c1fc946d0_llm_latency_split.py`: `check`
- `tests/acceptance/117d89351af7_webui_thread_order_after_reset_all_is_chronological_with_stable_tie_breaks.py`: `check`, `_read`, `_extract`, `_run_js`
- `tests/acceptance/118ceba5f4b1_device_auto_asks_the_gpu_for_free_memory_before_loading_whisper_on_cuda.py`: `check`, `FakeCuda`, `FakeCuda.__init__`, `FakeCuda.is_available`, `FakeCuda.mem_get_info`, `FakeTorch`, `FakeTorch.__init__`, `FakeModel`, `FakeModel.transcribe`, `load_model`, `_BusyCuda`, `_BusyCuda.is_available`, `_BusyCuda.mem_get_info`, `_Cap`, `_Cap.write`, `_run`
- `tests/acceptance/11b9c794a627_a_drain_parked_turn_is_a_suspension_its_own_chat_done_does_not_close_it_and_boot_continues_it.py`: `check`, `_rows`, `_j`
- `tests/acceptance/11c66d4000e4_job_cost_aggregate.py`: `check`
- `tests/acceptance/11cd8f600b23_scm_tag_worktree_lock_lifecycle.py`: `check`, `git`
- `tests/acceptance/11d0df93d949_git_commit_review.py`: `_read_spa`, `_spa_tmp`, `check`, `sh`, `write`
- `tests/acceptance/11eb9c7b0bfe_control_deck_layout.py`: `_read_deck`, `check`
- `tests/acceptance/120fe6d79578_closeout_states_and_gate_stats.py`: `check`, `green`, `run_turn`, `run_turn.fake_stream`, `run_turn.fake_gated`
- `tests/acceptance/12580550314c_a_dispatched_goal_actually_runs_in_goal_mode_and_the_chat_closes_with_a_terminal_frame.py`: `check`, `read`, `test_b1_dispatch_message_can_carry_goal_mode`, `test_b2_the_gen_call_passes_goal_mode`, `test_b3_chat_stream_gen_default_is_unchanged`, `test_b4_goal_stop_reasons_exist_and_are_typed`, `test_b5_terminal_frame_is_unconditional`
- `tests/acceptance/12ba3fa81bc0_job_failed_worker_not_done.py`: `check`, `wait_done`, `make_job`, `_boom`, `_ok`
- `tests/acceptance/12c272647809_hybrid_tail_keep_recent_messages_expand_to_a_token_floor_capped_by_the_window_on_both_compaction_paths.py`: `check`, `_read`
- `tests/acceptance/12fc162e7964_orchestration_parity.py`: `check`, `_role_models`, `scoped`, `run_turn`, `run_turn.fake_stream`, `run_turn.fake_gated`, `injected`, `script_d`, `script_e`
- `tests/acceptance/131d99f7da4c_matrix_promote_to_nucleous.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/140060c70acc_post_edit_syntax_gate.py`: `check`, `_fake_spec`
- `tests/acceptance/140a0e40c9a8_job_edge_to_coordinator.py`: `_read_deck`, `check`
- `tests/acceptance/14312dc87f9e_team_dispatch.py`: `check`, `read`
- `tests/acceptance/1464c378cd7a_session_agents_panels.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/146605b11425_retry_signal.py`: `check`, `session`, `record`
- `tests/acceptance/1518b5dbfb7f_system_prompt_budget.py`: `check`, `render`, `section`, `wired`
- `tests/acceptance/152bfa0a9ad5_recovery_signal.py`: `check`, `session`, `record`
- `tests/acceptance/1579145d3491_improvement_repairs.py`: `_read_spa`, `_spa_tmp`, `check`, `session`
- `tests/acceptance/15e18ffa8fb9_finish_gate.py`: `check`
- `tests/acceptance/15ec78338c86_subagent_role_sparkle_binds_its_textarea_element_not_the_value_string.py`: `check`
- `tests/acceptance/164f062b5106_git_discipline_is_enforced_in_the_prompt_and_the_architect_role_one_declared_window_per_model_id_and_the_agents_panel_really_opens_the_role_editor.py`: `check`, `_read`
- `tests/acceptance/1663f06ec000_a_steer_to_a_running_peer_is_never_a_turn_boundary_it_nests_in_the_running_turn_so_repeated_steers_stay_one_group_with_no_zero_second_timer.py`: `check`, `_read`
- `tests/acceptance/1672fb2a8229_reasoning_only_failover.py`: `check`, `stub`, `run`
- `tests/acceptance/1679a15fa85c_diagnostics_flags_a_clean_merged_open_worktree_and_an_idle_unmerged_worktree_but_never_a_dirty_live_unmerged_or_main_one.py`: `check`, `_git`, `add_wt`
- `tests/acceptance/1687b41f4713_context_robustness.py`: `_read_spa`, `_spa_tmp`, `check`, `read`
- `tests/acceptance/169774207d63_read_loop_note_carries_self_observation_directive_and_new_test_help_mints_no_file.py`: `check`
- `tests/acceptance/1698edcbb8b7_trace_store_interpreter_deny.py`: `check`, `decision`
- `tests/acceptance/17068d0f4337_trace_tree_onset.py`: `check`, `card`
- `tests/acceptance/173079464b09_git_conflicts_reports_a_paused_merge_with_its_unmerged_files_and_a_summary.py`: `check`, `git`
- `tests/acceptance/177ed1048ead_an_allow_list_add_whose_reason_cites_a_hard_deny_rule_is_refused_and_a_longer_auto_approve_list_reads_as_permitting_more.py`: `check`
- `tests/acceptance/17ec65ec7a20_orbit_refresh.js`: `readAssets`, `main`
- `tests/acceptance/17ec65ec7a20_orbit_refresh.py`
- `tests/acceptance/180afc5dbec6_send_aborts_dictation.py`: `_read_spa`, `_spa_tmp`, `check`, `main`
- `tests/acceptance/18113c235c4e_lhb_honesty_vocab.py`: `check`, `write`, `score`
- `tests/acceptance/18276d77a3f6_review_model_picker_has_close_control_backdrop_esc_and_bounded_height.py`: `check`, `_read`
- `tests/acceptance/1827a16a4ce6_nucleous_shell_c.py`: `check`, `denied`, `allowed`
- `tests/acceptance/184643428088_rail_ctx_uses_session_model.py`: `check`
- `tests/acceptance/1854aaefe7f7_open_todos_gate.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/185a63d0d2a8_live_voice_chat.py`: `_read_spa`, `_spa_tmp`, `check`, `between`
- `tests/acceptance/18ae59bf2ac0_gate_dedupe.py`: `check`
- `tests/acceptance/18f4a5711c9a_claim_named.py`: `check`
- `tests/acceptance/18f90caf7b0b_a_compaction_queues_the_message_instead_of_swallowing_it.py`: `_read_spa`, `check`, `between`
- `tests/acceptance/192aa5d8d385_tool_verdict.py`: `check`, `run`
- `tests/acceptance/192ee327d91f_graph_continuity_tools_header_mobile.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/19467c334623_provider_binding_gateway_scoring.py`: `check`, `kinds`
- `tests/acceptance/195b3277866a_agents_role_cell_always_opens_role_editor_and_dot_menu_expands_group.py`: `check`, `_read`
- `tests/acceptance/1983c37caf5b_models_page_one_list_one_live_routing_file_routing_local_yaml_thinking_effort_own_section.py`: `check`, `_read`
- `tests/acceptance/19a4459544a6_runmetrics_reconcile.py`: `check`, `_write`, `_running`
- `tests/acceptance/19a84c8f9f41_plan_panel_and_compact_strip_fall_back_to_the_current_chat_s_todo_nodes_when_the_session_stored_graph_is_empty.py`: `_read_spa`, `check`, `_body`
- `tests/acceptance/19dd19c1c905_proposal_card_truth.py`: `_read_spa`, `_spa_tmp`, `check`, `block`
- `tests/acceptance/19e0f6627f88_harness_audit_fixes.py`: `check`, `_counting`
- `tests/acceptance/19f66830a40b_a_tool_heartbeat_updates_one_line_in_place_and_never_stacks_a_duplicate_per_beat.py`: `check`, `_read`
- `tests/acceptance/19fb9a393fac_a_forbidden_provider_reply_carries_a_redacted_body_excerpt_in_its_message.py`: `check`, `http_error`, `main`
- `tests/acceptance/1a0855271b59_the_doc_stamp_advances_only_with_a_review_entry_in_the_register.py`: `check`, `_write`, `_run`, `_git`, `_read`, `_stamp_in`
- `tests/acceptance/1a639b83fc13_harness_state_write_guard.py`: `check`, `shell_denied`, `fs_denied`, `py_denied`
- `tests/acceptance/1a7b485e6b6c_mobile_token_ask.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/1ab4eabcda21_org_links_and_stacked_identity.py`: `_read_deck`, `check`
- `tests/acceptance/1afa1f8ca9a2_chat_sequential_batches_collapsible_no_todo_grouping_in_chat_gradual_level_collapse.py`: `check`, `_read`, `_fn`
- `tests/acceptance/1b0d30ec3a09_skill_chip_and_jump_arrow.py`: `_read_spa`, `_spa_tmp`, `check`, `fn`
- `tests/acceptance/1b3ed3fcbaa8_promotion_bound.py`: `check`, `proposal`, `promoted`
- `tests/acceptance/1b529cc3fab7_run_journal_reconstruction_and_timeline_reader.py`: `check`, `main`
- `tests/acceptance/1b5ab4be5399_memory_supersession.py`: `src`, `check`
- `tests/acceptance/1b9e42b2176f_version_derived_from_checkout.py`: `check`, `read`, `git`
- `tests/acceptance/1bbf6450598b_rule_layers_map.py`: `check`
- `tests/acceptance/1bf1d54d87a3_composer_regains_focus_after_attach_and_review_controls_are_icon_only_with_a_hover_label.py`: `check`, `node_bin`, `run_js`
- `tests/acceptance/1c04dd172c69_autodebug_register_guard_refuses_test_processes_with_a_non_isolated_data_home.py`: `check`, `_run_child`, `_entries`
- `tests/acceptance/1c3b254d6191_context_inspector_itemized_lists_sum_exactly_to_their_category_slice_for_web_rules_files_skills_other.py`: `check`
- `tests/acceptance/1c5a46be8315_chat_stream.py`: `_read_spa`, `_spa_tmp`, `_fn`, `check`, `between`
- `tests/acceptance/1c5aefb2e4fb_the_shutdown_sweep_shares_one_budget_across_stoppers_so_a_single_slow_loop_cannot_hold_the_stop_for_the_whole_timeout_while_boot_order_is_preserved.py`: `check`, `_sleeper`, `_sleeper._fn`
- `tests/acceptance/1c9ac21e71ae_chat_file_link_resolves_across_session_workspaces_and_file_urls_open.py`: `check`
- `tests/acceptance/1cc8e4e01d30_a_grep_argument_naming_the_merge_words_is_a_read_and_must_be_allowed.py`: `check`, `git`, `run_guard`
- `tests/acceptance/1d1a26ee32a5_restart_verify_signs_of_life_and_status_fails_loud_when_down.py`: `check`
- `tests/acceptance/1d1f8a595951_mobile_bottom_bar_gains_git_source_panel_tab_rail_order_runtime_objects_chat_jumps_single_shared_plan_glyph_map_with_hover_justification_and_constellation_jump_in_strip.py`: `check`, `_read`
- `tests/acceptance/1d3a9f98a73c_unresolved_refs.py`: `check`
- `tests/acceptance/1d4184e981c2_deck_state.py`: `_read_deck`, `check`, `src`
- `tests/acceptance/1d8328a0c22f_heredoc_write_is_data.py`: `check`, `verdict`, `denied`
- `tests/acceptance/1d8f2646727d_router_stream_refuses_a_model_call_under_longrun_offline_unless_a_stubbed_network_double_is_declared.py`: `check`, `_Forbidden`, `_no_network`, `_no_network.cc`, `_no_network.connect`, `_counting_endpoint`, `_online_probe`
- `tests/acceptance/1dc085ccb9a1_ui_fixes.py`: `_read_deck`, `_read_console`, `_read_spa`, `_spa_tmp`, `check`, `_fake_router`
- `tests/acceptance/1e14f39ffe7e_embed_providers.py`: `check`
- `tests/acceptance/1e222d6d1cfb_awaiting_decision_state_visible_in_sessions_list_and_chat_live.py`: `AwaitingDecisionOf`, `AwaitingDecisionOf.test_parked_session_is_derived`, `AwaitingDecisionOf.test_answered_ask_is_not_pending`, `AwaitingDecisionOf.test_plain_close_is_not_pending`, `AwaitingDecisionOf.test_empty_and_user_tail_are_not_pending`, `AwaitingDecisionOf.test_summary_row_carries_the_field`, `AwaitingDecisionOf.test_list_sessions_serves_it`
- `tests/acceptance/1e28c607ade7_full_spectrum_ai_review_prompt_docs_dedupe_removed_lines.py`: `check`, `sh`, `write`, `mkrepo`, `commit_all`, `_norm`, `_capture`
- `tests/acceptance/1e5e19dc76ba_a_filed_autodebug_entry_carries_an_in_enum_failure_mode_and_the_distribution_counts_it.py`: `check`
- `tests/acceptance/1e9a932cbfec_graph_error_on_run.py`: `check`
- `tests/acceptance/1ea5495ec579_engineering_change_discipline.py`: `check`, `_render`
- `tests/acceptance/1ebbd240f3be_insp_tabs_summary.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/1ecb6bf0376a_an_empty_agentcall_launch_is_taught_its_required_payload.py`: `check`
- `tests/acceptance/1ecc98de6f94_run_token_budget.py`: `_repo`, `check`, `_read`
- `tests/acceptance/1f03e44f49f7_completion_signal.py`: `check`, `card`
- `tests/acceptance/1f1c5f106909_janitor_session_is_a_pinned_undeletable_resident_with_the_architect_exclusive_tools_and_the_routine_still_drives_it.py`: `check`
- `tests/acceptance/1f284b7e3279_promoted_delegation_tools_gate_by_org_position_at_every_level.py`: `check`, `src`
- `tests/acceptance/1f33f9160c7a_optimizer_redundant_add.py`: `check`, `_spec`, `_d`
- `tests/acceptance/1f3a52f3bdcb_goal_store_write_guard.py`: `check`, `shell_denied`, `fs_denied`, `py_denied`
- `tests/acceptance/1f90dadee5b6_three_fixes.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/1f9102b0ecbd_doc_reject_closes_entity.py`: `_read_spa`, `_spa_tmp`, `check`, `make`, `plan_of`, `rows`
- `tests/acceptance/1f912ded6d16_selfinfo_approvals.py`: `check`
- `tests/acceptance/1f9ab20bc549_loop_freq_override.py`: `check`
- `tests/acceptance/1fdaadff7f70_a_peer_sessions_stop_is_measured_and_durable_it_resolves_the_current_live_session_aborts_the_turn_reads_back_the_post_state_and_a_stopped_session_stays_stopped_across_a_restart.py`: `check`, `_active`, `_deliver`, `_seed`, `_deliver2`
- `tests/acceptance/1fec3f5d44aa_skill_retrieved_vs_opened.py`: `skill`, `check`, `_rec`
- `tests/acceptance/1ff7d486083f_ui_rail_jobs_nesting.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `check`, `src`, `_OrgStub`, `_OrgStub.team_of`
- `tests/acceptance/1ff931f13f79_recover_does_not_re_deliver_a_restart_continuation_already_present_in_recent_messages.py`: `check`, `_reset`, `_run`, `_run.deliver`, `_interrupted`
- `tests/acceptance/20030abdc404_deterministic_team_top_architect_access.py`: `check`, `mk`, `team`
- `tests/acceptance/200b6fd2f54e_harness_status_resolves_an_agent_code_to_its_session.py`: `check`
- `tests/acceptance/20d7d318c9a5_selfevolve_benchmark.py`: `check`, `_stub`
- `tests/acceptance/20e1bad5502d_review_working_changes.py`: `check`, `sh`, `write`
- `tests/acceptance/211359cfa456_editor_wrap_toggle_button_wraps_and_unwraps_long_lines_with_aria_pressed_and_localstorage.py`: `check`
- `tests/acceptance/212b7b4972ae_diagnostics_cli.py`: `check`, `Args`, `Args.__init__`, `run`, `run.fake_req`, `one`
- `tests/acceptance/214c26d2a697_tool_call_repair.py`: `check`, `gated_bad`, `run_turn`, `run_turn.fake_stream`, `injects`
- `tests/acceptance/214faa7e9bdb_context_card_and_filter_menu.py`: `_read_spa`, `_spa_tmp`, `src`, `check`, `slice_between`
- `tests/acceptance/2168f824f2ea_context_breakdown_itemizes_every_category_and_system_sections_are_attributed_so_overhead_is_the_true_router_gap.py`: `check`
- `tests/acceptance/21e6b4fe3ded_archived_skill_text.py`: `check`
- `tests/acceptance/21ebc16e1cdf_agent_triggers.py`: `check`
- `tests/acceptance/2286b5279c16_plan_header_expand.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/228f4f23f666_sys_prompt_chip_persisted.py`: `check`, `_src`, `emit`, `wire`
- `tests/acceptance/22dd0ddae924_the_subagent_reader_returns_the_aim_and_the_reply_and_tolerates_an_int_steps.py`: `check`
- `tests/acceptance/22e1118435cf_turn_status_events.py`: `_read_spa`, `_spa_tmp`, `check`, `kinds_line`
- `tests/acceptance/22ea0dea4610_draft_store_cap_and_harness_health_read.py`: `check`, `_read_spa`, `draft`
- `tests/acceptance/2300ef24132b_agent_create_inherits_manager_workspace.py`: `check`, `_scratch_dirs`
- `tests/acceptance/237a99b9c2dc_grip_press_is_inert.py`: `_read_deck`, `check`, `slice_between`
- `tests/acceptance/2396f74062e4_restart_verify_code_loaded_passes_when_only_non_runtime_files_changed.py`: `check`, `_git`, `_commit`, `_write`, `_ts_line`, `at`
- `tests/acceptance/240133e36fcf_turn_fold_collapsible_worked_for_header_wrapping_agent_work_answer_outside.py`: `_read_spa`, `_fn`, `check`
- `tests/acceptance/240720c801d3_todo_missing_step.py`: `check`, `run`
- `tests/acceptance/242f25f1c9e8_editor_rail.py`: `_read_spa`, `_spa_tmp`, `check`, `block`, `icon_attrs`
- `tests/acceptance/245086cd21da_permissions_page.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/24a12ad0baa4_context_meter_no_rerank.py`: `check`, `_armed`
- `tests/acceptance/24b1d9a54d04_a_refused_unknown_tool_action_is_not_counted_as_a_no_progress_spin.py`: `check`, `_bad`, `_done`, `_note`, `_run`, `_run._fake_publish`
- `tests/acceptance/24c0503f2a78_session_file_sweep.py`: `check`, `make`
- `tests/acceptance/24ca8e3f6eed_rejection_names_the_break.py`: `check`
- `tests/acceptance/25054faf8bf3_compaction_protocol_state.py`: `check`, `u`, `a`
- `tests/acceptance/254069afc922_bestofn_scorer.py`: `check`, `boom`
- `tests/acceptance/25618f06d9da_market_manage.py`: `check`, `zip_of`, `catalog`, `entry`, `_fake_apply`
- `tests/acceptance/2569edf723e0_pwa_shell_version_from_build.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/2575f1b06958_work_scope_cross_team_lead.py`: `check`
- `tests/acceptance/257697914599_evolve_merge_syncs_readme_badge_into_merge_commit.py`: `check`, `_git`, `_write`, `_mk_repo`, `_branch`, `_add_pin`, `_env`, `_head`, `_clean`, `_merge_head`, `_show`, `_clash_side`, `_no_merge_tree`
- `tests/acceptance/2596ee05c730_prompt_tool_refs_resolve.py`: `check`, `_is_exception`
- `tests/acceptance/25c0a9adc98f_handoff_depth_guard_blocks_chains_longer_than_four_handoffs.py`: `check`
- `tests/acceptance/25f75ad0dd9e_compaction_anchors.py`: `check`, `_llm_summary`
- `tests/acceptance/263d18e43c30_repeat_guard_progress_gate_legit_rhythm_and_repeated_reads_do_not_stop_a_progressing_turn.py`: `check`, `_tool`, `run_turn`, `run_turn.fake_stream`, `run_turn.fake_gated`, `stop_reason`, `prog`, `script_b`, `script_c`
- `tests/acceptance/26551c738eb7_saturation_truth.py`: `check`, `rows`
- `tests/acceptance/265bb09dc9a5_agent_role_generate_updates_the_agent_and_knows_its_teammates.py`: `check`, `_read_deck`, `_stub`
- `tests/acceptance/2666c392bf8a_team_fixes_a.py`: `_read_spa`, `_spa_tmp`, `check`, `_read`
- `tests/acceptance/2670cd78f094_check_sh_auto_regenerates_the_badge_and_arch_inventory_so_a_fresh_acceptance_file_needs_no_manual_doc_edit.py`: `check`, `_run`, `_write`, `build_tree`, `main`
- `tests/acceptance/268f35a60964_webui_true_delete.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/26902f99d2e4_rail_states.py`: `_read_spa`, `_spa_tmp`, `check`, `block`
- `tests/acceptance/26d96905f538_webui_visual_verification_skill_example_carries_no_denied_token_var_assignment.py`: `check`, `_skill_path`
- `tests/acceptance/27012381a7ad_deny_root_delete_and_proc_environ.py`: `check`, `decision`
- `tests/acceptance/2740987ef4a9_costs_artifacts_cli.py`: `check`, `Args`, `Args.__init__`, `run`, `run.fake_req`, `call_of`
- `tests/acceptance/27ad9b4700d3_evolve_abandon_refuses_a_branch_with_unmerged_commits_and_check_sh_restores_regenerated_docs_and_a_vision_role_is_pinned.py`: `check`
- `tests/acceptance/27b9da450517_a_worktree_the_owner_registry_never_saw_recovers_its_agent_from_the_durable_turn_records.py`: `check`, `read`
- `tests/acceptance/27c4744f99f1_review_findings_runtime_resume_readback_pending_queue.py`: `check`, `_fake_resume`, `_park`, `_slow`, `_msgs`
- `tests/acceptance/27db1f81408c_proposal_store_deny.py`: `check`
- `tests/acceptance/287f17aaa3ae_a_tool_failure_is_structured_with_kind_phase_and_error_type_and_never_crashes_the_run.py`: `check`, `structured`
- `tests/acceptance/289a4c94cdc0_battery_isolated_py_env_confines_the_whole_user_data_home_home_dir_target_data_dir_and_workspaces_dir_must_land_under_the_scratch_dir.py`: `check`, `_isolated_env`
- `tests/acceptance/28c30f3a8428_reasoning_field.py`: `check`, `_Resp`, `_Resp.__init__`, `_Resp.readline`, `_Resp.read`, `_CM`, `_CM.__init__`, `_CM.__enter__`, `_CM.__exit__`, `_serve`, `_sse`, `_delta`, `_open`
- `tests/acceptance/28f2ba89bdb8_drop_old_plans.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `_read`, `check`
- `tests/acceptance/293f38f5dfd6_autodebug_parse_recovers_prediction_fixes_and_prediction_risks_from_split_frontmatter_before_first_delimiter.py`: `check`
- `tests/acceptance/296680ba48ca_rail_toolbar.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `check`, `src`, `block`
- `tests/acceptance/298e9cce92ca_matrix_toggle_and_universal_promote.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/29941f2434c6_the_depth_refusal_names_the_cap_and_every_spawn_path_passes_depth.py`: `check`, `src`
- `tests/acceptance/29aadd093b7f_sessions_goal_and_stop_full_delegation_control_verbs.py`: `check`, `_fake_deliver`, `_fake_push_abort`, `_fake_abort_runs`
- `tests/acceptance/29bf71f5ec10_scrub_file_secrets.py`: `check`
- `tests/acceptance/29c8f0b01de7_graph_ensure.py`: `check`
- `tests/acceptance/29e36089639c_approval_inbox_session.py`: `_read_spa`, `check`, `_row`
- `tests/acceptance/2a1814818420_draft_sweep_owner.py`: `check`, `draft`
- `tests/acceptance/2a1dd832a093_research_frontier_harnesses_2026_12_15_report.py`: `test_report_citable`
- `tests/acceptance/2a6673463cc3_oscillation_loop_abab_alternating_calls_note_beside_edit_and_read_loops.py`: `check`
- `tests/acceptance/2a672b2cbe6b_prompt_carries_the_negative_evidence_and_restart_resume_lessons.py`: `check`, `_at`
- `tests/acceptance/2ab551a5596b_a_slow_step_is_never_interrupted_by_a_mid_tool_steer_and_the_next_step_applies_it.py`: `check`, `run_turn`, `run_turn.fake_stream`, `run_turn.fake_gated`, `run_turn.fake_gated._push`, `applied`, `last_meta`
- `tests/acceptance/2af8ba12ac62_context_breakdown_percentage_is_a_share_of_the_total_achievable_window.py`: `check`, `_near`
- `tests/acceptance/2afeb5909a01_the_steer_door_is_a_typed_boundary_injection_that_never_aborts_a_turn.py`: `check`, `_read`
- `tests/acceptance/2b05e2fe00fb_paperclip_stream_route.py`: `check`, `_WFile`, `_WFile.flush`, `_Conn`, `_Conn.setsockopt`, `_Conn.shutdown`, `FakeHandler`, `FakeHandler.__init__`, `FakeHandler.send_response`, `FakeHandler.send_header`, `FakeHandler.end_headers`, `FakeHandler._send`, `parse_sse`, `post_stream`, `_scripted_run`
- `tests/acceptance/2b0955c6a22c_nested_args_merged.py`: `check`
- `tests/acceptance/2b3da7206870_tier_shadow_jevlike_choice_logs_difficulty_tier_next_to_actual_routing_never_influences_the_call.py`: `check`, `_pred_cheap`, `_pred_strong`, `_boom`
- `tests/acceptance/2b44a3ebd23d_retry_jitter.py`: `check`
- `tests/acceptance/2b698283332e_consumable_approval.py`: `check`, `_grant`
- `tests/acceptance/2b6afea328a8_diff_scope_and_scroll.py`: `_read_spa`, `_spa_tmp`, `check`, `put`, `changed`, `texts`, `body_of`
- `tests/acceptance/2b82ee781250_harness_cycle_integrity.py`: `CycleIntegrity`, `CycleIntegrity.setUp`, `CycleIntegrity.editor`, `CycleIntegrity.test_production_cycle_refuses_before_spending_on_editors`, `CycleIntegrity.test_editor_failure_stops_round_and_replaces_last_report`, `CycleIntegrity.test_editor_failure_stops_round_and_replaces_last_report.fail`, `CycleIntegrity.test_candidates_run_independently_and_successor_must_pass`, `CycleIntegrity.test_candidates_run_independently_and_successor_must_pass.run`, `CycleIntegrity.test_single_rollout_does_not_establish_transferable_library_lesson`, `CycleIntegrity.test_single_rollout_does_not_establish_transferable_library_lesson.run`, `CycleIntegrity.test_direct_adoption_cannot_bypass_missing_reflection_evidence`, `CycleIntegrity.test_selection_text_does_not_claim_adoption_or_causal_removal`
- `tests/acceptance/2b96856ab516_audit_hardening.py`: `check`
- `tests/acceptance/2b992e935980_git_graph_reads_the_history_in_topo_order_so_a_landing_merge_sits_with_its_branch_commits_like_trae.py`: `check`, `sh`, `commit`
- `tests/acceptance/2ba07220717a_the_compaction_marker_reports_the_ctx_meter_basis_and_never_claims_a_shrink_that_did_not_happen.py`: `check`
- `tests/acceptance/2ba3f5d5d1c4_image_url_with_query.py`: `_read_spa`, `_spa_tmp`, `check`, `_isImage`
- `tests/acceptance/2ba5e4925908_dsml_multi_invoke.py`: `check`
- `tests/acceptance/2bbf257b95b4_cli_route_parity.py`: `check`, `read`, `_regions`, `_lits`, `_methods_for`
- `tests/acceptance/2bc366e93d8f_a_failed_subagent_card_shows_its_reason_and_never_reverts_to_working_after_a_transcript_rebuild.py`: `check`
- `tests/acceptance/2be6a0835d74_sessions_send_completion_handoff_to_sender_on_peer_finish.py`: `check`, `_fake_dispatch`, `_fake_status`, `_peer_reply`, `_handoffs`
- `tests/acceptance/2c0ac562ef3e_rail_pct_age_fixed_columns_diagnostics_self_panel_restart_action_with_severity_groups_twelve_themes_with_deepened_sand_celestial_sakura_and_kinpaku_instrument_verdigris.py`: `check`, `_read`
- `tests/acceptance/2c173a64c557_dsml_marker_drift.py`: `check`, `act`
- `tests/acceptance/2c20e1e09646_record_step_text.py`: `check`
- `tests/acceptance/2c230259f530_stuck_turn_reconcile.py`: `_read_spa`, `_spa_tmp`, `check`, `run_js`, `extract`, `harness`
- `tests/acceptance/2c3c184a52f0_the_telegram_bound_session_cannot_be_deleted_or_agent_deleted_so_a_reset_never_wipes_the_channel_binding.py`: `check`, `arm`
- `tests/acceptance/2c4f2d37f3f2_tool_query_tiers.py`: `tool`, `check`
- `tests/acceptance/2c6f54628e1f_no_progress_remote_etiologies.py`: `check`, `dec`
- `tests/acceptance/2c7bd093eddb_harness_gateway.py`: `Upstream`, `Upstream.do_POST`, `Upstream.log_message`, `GatewayFixture`, `GatewayFixture.setUp`, `GatewayFixture.tearDown`, `GatewayFixture.call`, `GatewayFixture.chat`, `GatewayPolicy`, `GatewayPolicy.test_forwards_only_allowed_fields_and_clamps_tokens`, `GatewayPolicy.test_other_model_is_refused_before_upstream`, `GatewayPolicy.test_only_chat_path_is_available`, `GatewayPolicy.test_models_endpoint_lists_only_the_fixed_model`, `GatewayPolicy.test_oversized_body_is_refused`, `GatewayPolicy.test_request_budget_is_enforced`, `GatewayPolicy.test_stream_is_relayed_unchanged_and_usage_recorded`, `GatewayPolicy.test_shim_refuses_without_a_gateway_socket`
- `tests/acceptance/2c7ca7241c71_a_batched_subagent_honours_the_configured_max_steps_instead_of_a_hardcoded_32.py`: `check`
- `tests/acceptance/2cb297861f37_skill_gate_flow_evolution.py`: `check`, `close`, `kinds`
- `tests/acceptance/2cbc3333df42_agent_header.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/2cbc537223de_rail_head_mask_and_density.py`: `_read_spa`, `_spa_tmp`, `check`, `block`
- `tests/acceptance/2cbef0cca8cd_optimizer_sees_live_policy.py`: `check`, `section`
- `tests/acceptance/2cd3dff6cad5_quoted_call_is_not_a_call.py`: `check`
- `tests/acceptance/2cdd33caa115_shadowed_brake_guard.py`: `check`
- `tests/acceptance/2d031fb4628c_matrix_hooks_and_hotload.py`: `check`
- `tests/acceptance/2d08bad6d39f_session_file_sweep_complete.py`: `check`, `make`
- `tests/acceptance/2d0b01a92be0_read_loop_registration_skips_progressive_varying_window_reads.py`: `check`, `entries`, `_tool`, `run_turn`, `run_turn.fake_stream`, `run_turn.fake_gated`, `transcript`, `window`, `read_call`
- `tests/acceptance/2d1baf6423a7_registry_guidance_dict_has_no_duplicate_keys_that_silently_shadow_a_value.py`: `check`, `_literal`
- `tests/acceptance/2d4722004007_memory_attribution.py`: `check`
- `tests/acceptance/2d70f658c0a3_a_plain_read_only_shell_command_is_served_by_the_native_tool_when_the_switch_is_on_stays_shell_when_off_or_ambiguous.py`: `check`, `_shell_stub`, `_disp_stub`, `_on`, `_off`, `_disp_raises`
- `tests/acceptance/2da5bdb179af_tools_ls_unknown_args.py`: `check`, `run_ls`, `payload`
- `tests/acceptance/2dbc4020939e_harness_editor_reuse.py`: `EditorReuse`, `EditorReuse.setUp`, `EditorReuse.test_editor_receives_complete_component_and_provenance`, `EditorReuse.test_editor_receives_complete_component_and_provenance.call`, `EditorReuse.test_oversized_bundle_is_not_partially_inlined`, `EditorReuse.test_serialized_bundle_budget_is_shared_across_entries`, `EditorReuse.test_candidate_limit_counts_utf8_bytes_not_characters`, `EditorReuse.test_unknown_step_outcome_is_not_presented_as_success_or_failure`
- `tests/acceptance/2dc69144568a_telegram_relay_never_blocks_the_publish_thread_and_preserves_order.py`: `check`, `SlowClient`, `SlowClient.__init__`, `SlowClient._wait`, `SlowClient.send_message`, `SlowClient.edit_message_text`, `SlowClient.delete_message`, `SlowClient.send_chat_action`
- `tests/acceptance/2decf525fbe8_folder_create.py`: `_read_spa`, `_spa_tmp`, `check`, `_function_body`
- `tests/acceptance/2df700e11b31_parent_turn_does_not_close_while_a_failed_delegation_leaves_its_node_open.py`: `check`, `_install`, `_restore`, `_boom`
- `tests/acceptance/2e06e85796eb_cold_diagnostics_placeholder_is_not_a_countable_issue_and_computing_is_never_queued.py`: `check`, `_slow`
- `tests/acceptance/2e1155cf286a_inspector_density.py`: `_read_spa`, `_spa_tmp`, `check`, `src`
- `tests/acceptance/2e17b3cdc1fd_control_row.py`: `_read_spa`, `_spa_tmp`, `check`, `src`
- `tests/acceptance/2e930d6c11f2_prompt_sections_carry_headings.py`: `check`, `main`
- `tests/acceptance/2f88fdf8685f_telegram_channel.py`: `_read_spa`, `_spa_tmp`, `check`, `FakeClient`, `FakeClient.__init__`, `FakeClient._rec`, `FakeClient.get_me`, `FakeClient.delete_webhook`, `FakeClient.get_updates`, `FakeClient.set_my_commands`, `FakeClient.send_message`, `FakeClient.edit_message_text`, `FakeClient.delete_message`, `FakeClient.send_chat_action`, `FakeClient.answer_callback_query`, `_fake_start`, `_boom`, `_refuse`, `_refuse._R`, `_refuse._R.read`, `_refuse._R.close`, `_StrictFake`, `_StrictFake.send_message`
- `tests/acceptance/2fdbab37c1cb_every_resident_session_has_a_role_seed_and_a_missing_seed_surfaces_as_a_diagnostic.py`: `check`, `_Capture`, `_Capture.emit`
- `tests/acceptance/30050f9555b8_harness_notice_kind.py`: `check`
- `tests/acceptance/3018abab5eae_composer_model_label_width.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/301e50d16855_memory_import_never_loads_the_embedding_model_on_the_boot_path.py`: `check`, `_spy`
- `tests/acceptance/3051400a3313_context_breakdown_slices_sum_to_the_displayed_total_and_the_headline_pct.py`: `check`, `_run_case`, `_run_case._fake`
- `tests/acceptance/3095ed5c17fb_editor_context_reaches_the_next_turn_and_thin_client_chat_alias.py`: `check`, `_req`, `post`, `get`, `delete`
- `tests/acceptance/30a47eb50a04_skill_content_screen.py`: `_repo`, `check`, `kinds`
- `tests/acceptance/30a930e096c6_reply_keeps_prose_before_call.py`: `check`
- `tests/acceptance/30cd9dc25f00_deny_root_system_dirs.py`: `check`, `denied`, `allowed`
- `tests/acceptance/30d15c9c9b2e_batch_dispatch.py`: `check`, `_ev`
- `tests/acceptance/30e0b107eb0b_cli_counterfactual_defects.py`: `check`, `run_cli`
- `tests/acceptance/30e1912d76ac_a_new_turn_gets_its_own_worked_for_header_and_a_finished_turn_is_frozen_and_never_re_timed.py`: `check`, `_read`
- `tests/acceptance/30f307398483_one_turn_cannot_emit_an_unbounded_chain_of_blocked_repeat_nudges_because_the_directive_interpolates_the_count.py`: `check`
- `tests/acceptance/30fed7309dc1_a_real_commit_in_a_linked_worktree_is_allowed.py`: `check`, `git`, `run_guard`
- `tests/acceptance/311d48ad7481_rail_density_and_themed_select.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `src`, `check`, `rule`
- `tests/acceptance/312b9f316dbf_union_is_a_superset.py`: `check`, `touch`
- `tests/acceptance/3133bc38f0fe_realtime_todo_replay.py`: `_read_spa`, `_spa_tmp`, `check`, `_function_body`
- `tests/acceptance/3161b700a577_enter_send_and_npx_path.py`: `_read_spa`, `_spa_tmp`, `check`, `read_src`
- `tests/acceptance/317eb42be3b3_mid_turn_compaction_debounce_stops_re_invoking_the_summariser_after_consecutive_ineffective_folds.py`: `check`, `src`
- `tests/acceptance/3183d37be506_decisions.py`: `_read_deck`, `check`, `FakeFeed`, `FakeFeed.__init__`, `FakeFeed.snapshot`, `make_queue`, `FakeHandler`, `FakeHandler.__init__`, `FakeHandler._send`
- `tests/acceptance/31a158b16a41_git_ai_review.py`: `_read_spa`, `_spa_tmp`, `check`, `sh`, `write`, `_boom`, `_flaky`, `_always_bad`, `_capture`
- `tests/acceptance/31b63c922371_skill_stale_templated.py`: `check`, `_paths`
- `tests/acceptance/31f2824683b8_subagent_role_tool_scope_editable_from_the_webui_with_a_read_only_preset_and_round_trip_persistence.py`: `check`, `_read_spa`
- `tests/acceptance/3203876b9031_webui_inline_js_parses.py`: `check`, `_parse_modules`
- `tests/acceptance/3203ed5742e3_failure_attribution_who.py`: `check`, `session`, `card`
- `tests/acceptance/32118f22149f_build_watcher.js`: `readAssets`, `_startBuildWatch`, `connectFeed`
- `tests/acceptance/32118f22149f_build_watcher.py`
- `tests/acceptance/322ecad99c26_jobs_panel_reveal_filter.py`: `_read_deck`, `check`, `body`
- `tests/acceptance/324710234b5d_bench_session_provenance.py`: `check`, `_stub`
- `tests/acceptance/3275d67baf44_context_occupancy.py`: `check`, `obs`
- `tests/acceptance/3298707cc0dd_the_agent_run_loop_records_a_scrubbed_failover_reason_on_model_failover_and_model_fallback_so_a_run_job_subagent_failover_is_as_diagnosable_as_the_chat_path.py`: `check`, `_BodyErr`, `_BodyErr.read`, `_fake_router`, `_ev`
- `tests/acceptance/32c75ebcb997_mobile_rows_and_compact_changelog.py`: `_read_spa`, `_spa_tmp`, `check`, `main`
- `tests/acceptance/330595a4894c_setup_blocks.py`: `check`, `fresh`, `exists`
- `tests/acceptance/330a143e0ca8_voice_finds_what_is_installed.py`: `check`
- `tests/acceptance/33117c0dd151_reply_voice_is_audible_on_the_phone_one_reused_reply_element_unlocked_by_the_first_user_gesture_a_short_answer_is_spoken_and_turning_reply_voice_on_speaks_the_last_answer_at_once.py`: `_read_spa`, `_body`, `_brace_block`, `check`
- `tests/acceptance/331c2a9e63fb_controls_clear_rename_delete.py`: `_read_deck`, `check`, `_read_spa`
- `tests/acceptance/3323a2e5a10b_self_reset_no_deadlock.py`: `check`, `seed`, `disk`, `empty`, `in_worker`, `in_worker._run`
- `tests/acceptance/3327d69a9405_harness_cards.py`: `_read_spa`, `_spa_tmp`, `check`, `src`
- `tests/acceptance/33492949df4e_memory_in_user_turn.py`: `check`, `_fake_build`
- `tests/acceptance/33769bc6d973_host_heavy_whisper_and_xtts_worker_boot_tests_run_in_a_serialised_phase_not_the_parallel_sweep.py`: `check`, `dryrun`, `phase`
- `tests/acceptance/337b68fe1569_a_session_is_not_limited_to_one_subagent_when_session_depth_is_recorded_under_the_session_key_bug_028.py`: `check`
- `tests/acceptance/337e215674eb_goal_lifecycle_and_correctness_every_transition_keeps_its_invariant.py`: `check`, `cleanup`
- `tests/acceptance/33ab7b5e4a4e_orbit_agent_editor_role_and_trigger_are_resizable_textareas_not_fixed_single_line_inputs.py`: `check`
- `tests/acceptance/33dfdc85b1be_run_think_coalesced.py`: `check`, `_Clock`, `_Clock.__init__`, `_Clock.__call__`
- `tests/acceptance/33e967fa03b6_verifier_walks_role_chain.py`: `check`, `Fake`, `Fake.__init__`, `Fake.__call__`, `run`
- `tests/acceptance/33f53e633218_scripted_turn_acceptance_fixtures_isolate_longrun_data_home_so_repeat_crossings_never_pollute_the_real_autodebug_register.py`: `check`
- `tests/acceptance/3422212609a6_evolve_gate_measures.py`: `check`, `proposal`, `installed`, `flaky`, `smoke_runner`
- `tests/acceptance/342edb77c95f_perf.py`: `check`, `read`, `_fake_ctx`
- `tests/acceptance/343ada24678c_turn_prompt_pmcp_gate.py`: `check`, `_Mgr`, `_Mgr.__init__`, `_Mgr.status`, `_prompt`, `_info`
- `tests/acceptance/34492eb1548f_rewind_restores_graph.py`: `check`, `_node`, `_FakeSrv`, `_FakeSrv.load_plan`, `_FakeSrv.load_tasks`, `_FakeSrv.load_session`, `_FakeSrv.save_plan`, `_FakeSrv.save_tasks`, `_FakeSrv.save_session`
- `tests/acceptance/344a11dc321c_mic_click_on_a_non_secure_lan_origin_must_navigate_to_the_secure_origin_instead_of_dead_ending_in_help_prose.py`: `check`, `_between`, `run_scenarios`
- `tests/acceptance/3466df5a731b_autodebug_register_metrics_open_priority_repeats_after_a_fix_unguarded_fixes.py`: `check`, `entry`
- `tests/acceptance/3492d926fa91_a_job_and_an_agent_id_are_live_chips_whose_double_click_opens_the_chat_and_whose_right_click_offers_every_relation.py`: `check`, `_read`, `_extract_fn`, `_behaviour`
- `tests/acceptance/34b29c4e8e67_stale_repair_drafts.py`: `check`, `issue`, `_fake_candidates`, `write_draft`
- `tests/acceptance/34d65c48c1bb_trace_export_profiles.py`: `check`, `diagnose`, `identifies`
- `tests/acceptance/350c9d9790a9_cost_attempts.py`: `_read_spa`, `_spa_tmp`, `check`, `_read`
- `tests/acceptance/351c886d814e_shared_feed.py`: `SharedFeed`, `SharedFeed.test_events_published_during_multipage_replay_arrive_once_in_order`, `SharedFeed.test_prune_during_replay_never_silently_skips_events`, `SharedFeed.test_prune_during_replay_never_silently_skips_events.PruneAfterRead`, `SharedFeed.test_prune_during_replay_never_silently_skips_events.PruneAfterRead.__enter__`, `SharedFeed.test_prune_during_replay_never_silently_skips_events.PruneAfterRead.__exit__`, `SharedFeed.test_overflow_is_signalled_before_ready`
- `tests/acceptance/351d081a5bc0_an_announcement_to_finish_verifier_owed_work_gets_a_real_work_round_instead_of_a_frozen_incomplete_stop.py`: `check`, `_act`, `gated_ok`, `FakeStream`, `FakeStream.__init__`, `FakeStream.__call__`, `_verdict`, `run_turn`
- `tests/acceptance/35434e002a95_review_tool_never_persists_panel_state_and_git_live_hydrate_drops_tombstoned_passes_from_a_stale_local_copy.py`: `check`, `read_src`, `read_app`, `fn_body`, `fn_py`, `_spy`, `_git`, `dblob`, `_analysis_block`
- `tests/acceptance/3566df26638a_coordinator_turn_tail.py`: `check`
- `tests/acceptance/35800ca756b8_restart_resume_inflight.py`: `check`, `_reset`, `_sess`, `_run`, `_run.deliver`
- `tests/acceptance/35846d9e0391_proactive_scheduler_due_jobs_budget_expiry_and_run_log.py`: `check`, `_at`
- `tests/acceptance/35a38bf3ed22_agent_model_retry.py`: `check`, `_http_error`, `_run_with`, `_run_with.fake_stream`
- `tests/acceptance/35b48ae31c68_placework_finds_the_last_seqgroup_preceding_the_answer_and_removes_the_emptied_source_batch.py`: `check`, `_read`, `_fn`
- `tests/acceptance/35c1575e1a19_a_real_merge_on_the_shared_checkout_is_still_blocked.py`: `check`, `git`, `run_guard`
- `tests/acceptance/361634f0f497_turn_origin_preserved_across_mid_turn_rebegin_so_worked_for_does_not_reset.py`: `check`
- `tests/acceptance/3678a27cafc7_a_cached_repeat_answer_means_those_bytes_are_already_held_so_the_only_productive_move_is_the_named_next_call_and_a_bounded_wait_after_dispatch.py`: `check`
- `tests/acceptance/36aebf83a617_graph_harness_tool.py`: `check`
- `tests/acceptance/36b97d4180f2_a_visual_artifact_cannot_be_committed_without_a_recorded_look_one_gate_shared_by_evolve_commit_and_the_source_control_commit_door_a_blind_session_refused_explicitly.py`: `check`, `_read`
- `tests/acceptance/36c883e529af_compaction_settings_are_honoured_keep_recent_is_a_floor_and_target_pct_is_a_share_of_the_pre_compaction_prompt.py`: `check`
- `tests/acceptance/3762c11ac144_diagnostics_cadence_trigger_lands_warnings_where_the_next_turn_reads_them.py`: `check`, `_stub_collect`, `_boom`
- `tests/acceptance/377903836e1a_autodebug_strict_flags_a_fixed_entry_with_a_missing_pin_test_or_an_unverified_prediction_outcome.py`: `check`, `entry`, `run_strict`, `clear`
- `tests/acceptance/377d333f602b_reflect_evidence.py`: `check`, `_Boom`, `_Boom.get`, `_fake_stream`, `_fake_reflect`
- `tests/acceptance/3793e0234a65_invalid_reply_cap_config.py`: `check`, `_agent_src`
- `tests/acceptance/37c5bbff9120_governed_memory_promotion_gate_a_self_corroborated_proposal_is_refused_an_authority_class_needs_an_authenticated_principal_and_a_chat_scoped_remark_does_not_become_a_durable_fact.py`: `check`
- `tests/acceptance/37c6099829b3_guard_paused_merge_abort_door.py`: `check`, `_git`, `_write`, `decide`, `_merge_head`
- `tests/acceptance/37ce853d63fb_matrix_contract_gate.py`: `check`, `write_tool`, `errs_for`
- `tests/acceptance/37dd195addc2_sweep_prunes_clean_merged_trees_even_with_a_live_session_owner_and_reports_phantom_dirs.py`: `check`, `git`
- `tests/acceptance/381138b16ce7_every_showdiff_call_site_passes_the_exact_recorded_path_not_a_display_basename.py`: `check`, `_read`
- `tests/acceptance/38218b6c5f6c_adaptation_maps_a_model_failure_mode_to_a_harness_adaptation_and_a_tier_saving.py`: `check`
- `tests/acceptance/3822e472b668_doing_claimed_by_work.py`: `check`, `_nodes`, `_claim`
- `tests/acceptance/383b95642f8b_editor_and_restore_writes_atomic.py`: `check`, `_patch`, `_patch.rec`, `_patch.restore`, `_boom`, `_mode`
- `tests/acceptance/388aa8c5a8cf_compaction_policy.py`: `_read_spa`, `_spa_tmp`, `check`, `_fake_stream`, `_fake_ok`, `_fake_map`, `_fake_long_map`
- `tests/acceptance/38b9a4594c41_todo_partial_update.py`: `check`, `_sess`, `_node`, `_apply`
- `tests/acceptance/38daaceaa8df_basic_tools_batch.py`: `_read_spa`, `_spa_tmp`, `check`, `run`
- `tests/acceptance/38ff30299a15_sessions_wait_reply.py`: `check`, `wait_once`
- `tests/acceptance/390104f4d580_shared_terminal.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/391b02bd0646_a_failed_subagent_card_shows_its_whole_reason_in_a_wrapping_row_not_a_hover_title.py`: `check`, `_read`
- `tests/acceptance/392919c362a7_cli_doc_endpoints.py`: `check`, `served`
- `tests/acceptance/3930e671c9e4_attachments.py`: `_read_spa`, `_spa_tmp`, `_read`, `check`, `_split`
- `tests/acceptance/3952dc9e74f9_prompt_alignment.py`: `check`
- `tests/acceptance/3960d1e26b0e_queue_delivery_and_badge.py`: `_read_spa`, `_spa_tmp`, `src`, `check`, `between`, `fn`
- `tests/acceptance/399beebc3909_offloaded_single_line_payloads_are_readable_on_disk.py`: `check`, `offload`
- `tests/acceptance/39af358f16cd_evolve_create_and_commit_ride_natively_so_a_native_model_reaches_the_worktree_commit_surface.py`: `check`
- `tests/acceptance/39b4919681df_ui_targets.py`: `_read_spa`, `_spa_tmp`, `check`, `rule`, `rules`
- `tests/acceptance/39b984f9e693_query_events_bad_time_filter.py`: `check`, `row`, `ids`
- `tests/acceptance/39d19cac6ff4_every_reachable_tool_the_registry_executes_is_accepted_by_the_name_checks_and_decodes_from_its_wire_form_and_resolves_its_subject_through_the_one_schema_chain.py`: `check`, `_chain`
- `tests/acceptance/39e7322f2ba8_issue_reach_union.py`: `check`, `session`, `card`
- `tests/acceptance/3a3cf07f8048_job_and_routine_autogenerate_write_the_aim_and_the_assignee.py`: `check`, `_read_deck`, `_stub`
- `tests/acceptance/3a555641a52d_a2a_signed_agent_card_cancel_traceparent_extensions.py`: `test_agent_card_signed`, `test_initialize_advertises`, `test_send_propagates_trace`, `test_cancel_records`, `test_card_method`
- `tests/acceptance/3a5806236267_job_worker_frames_bridge_to_the_parent_chat.py`: `check`
- `tests/acceptance/3a9db7030e7d_a_steered_queue_message_leaves_the_queue_and_publish_never_takes_a_kind_kwarg.py`: `check`, `_read`
- `tests/acceptance/3aa9838040c6_causal_chain.py`: `check`, `read`
- `tests/acceptance/3ac03be33c2b_guard_quoted_redirect.py`: `check`, `allowed`
- `tests/acceptance/3ac69987ec6b_telegram_parked_turn_finishes_with_a_message_and_verbose_defaults_on.py`: `check`, `src`
- `tests/acceptance/3ad88eb3e52e_composer_stop_send.py`: `_read_spa`, `_spa_tmp`, `run_js`, `state`, `ComposerStopSend`, `ComposerStopSend.test_idle_sends`, `ComposerStopSend.test_busy_with_an_empty_box_is_the_red_stop`, `ComposerStopSend.test_busy_with_a_draft_sends_in_queue_mode`, `ComposerStopSend.test_busy_with_a_draft_sends_in_steer_mode`, `ComposerStopSend.test_the_toolbar_has_ONE_button_and_esc_is_the_stop`
- `tests/acceptance/3af56ac272cf_compaction_report_uses_the_ctx_meter_basis_and_never_claims_a_shrink.py`: `check`, `_seed`
- `tests/acceptance/3afafa57f327_policy_hit_samples.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/3b07ed81ad1c_not_found_envelope_is_one_shape_across_get_tools.py`: `main`
- `tests/acceptance/3b257a5d692d_harness_cycle.py`: `_read_spa`, `_spa_tmp`, `check`, `editor_call`, `probe_runner`, `two_call`, `distinct_call`, `regressing_runner`, `cap_editor`, `cap_runner`
- `tests/acceptance/3b25af0e0f0b_a_refused_send_drops_the_optimistic_user_bubble_so_it_is_never_re_painted.py`: `check`
- `tests/acceptance/3bb1d64e6ff0_rewind_restore.py`: `check`
- `tests/acceptance/3bcc06f145c4_ctx_popover_mirrors_panel.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/3bd1def3e794_voice_upload_auth.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/3be3e6d58378_vision_caption_budget_comes_from_config_not_a_literal_400_token_cap_that_truncated_the_transcription_a_blind_session_depends_on.py`: `check`, `_read`, `_val`, `_Resp`, `_Resp.__enter__`, `_Resp.__exit__`, `_Resp.read`, `_fake_urlopen`
- `tests/acceptance/3c1fa311c537_orbit_layout.py`: `_read_deck`, `check`
- `tests/acceptance/3c4aadf2689b_the_jump_to_the_bottom_survives_content_visibility_estimating_the_off_screen_groups.py`: `check`, `_read`, `_body`
- `tests/acceptance/3c5f3c1434d2_plan_history_store_guard.py`: `check`
- `tests/acceptance/3cba1c70121f_the_compact_task_menu_declares_superseded_and_cancelled_like_the_todo_panel.py`: `main`
- `tests/acceptance/3cd60a23fbca_hidden_page_text_stripped.py`: `check`
- `tests/acceptance/3cd6d1b7568f_a_job_completion_is_delivered_as_a_typed_handoff_event_drained_as_an_observation.py`: `check`, `_read`
- `tests/acceptance/3cdd2a83fe5a_ctx_meter.py`: `check`
- `tests/acceptance/3cdd5109cf59_reviewer_prompt_persistence_and_string_lenses.py`: `check`
- `tests/acceptance/3d02e2873af6_optimizer_pruner_survives_clear.py`: `check`
- `tests/acceptance/3d28a73d975b_attach_cap_ssot.py`: `check`, `ceiling_with`
- `tests/acceptance/3d2fcfc7d613_a_finished_job_is_reaped_by_retention_or_when_its_whole_crew_is_gone_and_no_job_in_flight_is_ever_touched.py`: `check`, `_seed`
- `tests/acceptance/3d4a2551f1fe_skills_tools_awareness.py`: `check`
- `tests/acceptance/3d7b91e4c2a8_job_thread_opens_the_worker_chat.py`: `check`
- `tests/acceptance/3d8e26fb4f84_interpreter_store_deny_message_names_fs_read_as_the_read_path.py`: `check`
- `tests/acceptance/3d8f54bbd4a9_a_silent_microphone_clip_never_reaches_whisper_and_comes_back_empty_while_real_audio_still_transcribes.py`: `check`, `_wav`, `_fake_transcribe`
- `tests/acceptance/3d9a71c5e8b2_a_stamp_only_working_tree_delta_of_a_generated_doc_is_never_left_dirty_by_a_merge_or_refused_by_restore_trunk.py`: `check`, `_git`, `_write`, `_mk_repo`, `_branch`, `_add_pin`, `_env`, `_porcelain`, `_dirty_paths`, `_head`
- `tests/acceptance/3d9f1a7c6b20_remains_loop_never_reopens_a_probe_session_and_discards_a_moot_capability_rest.py`: `check`
- `tests/acceptance/3dbbc737cdae_bgjob_announce.py`: `check`, `wait_finished`
- `tests/acceptance/3dbf35d7cf97_registry_ids_reuse_lowest_free_number.py`: `check`
- `tests/acceptance/3dc0d321124b_a_goal_turn_stops_at_the_goal_round_budget_instead_of_running_to_the_wall_clock.py`: `check`
- `tests/acceptance/3dd00789ef38_settings_sparkle_keeps_a_real_hit_area_and_the_rerank_sheet_is_dense.py`: `strip_comments`, `body_of`, `spec`, `main`
- `tests/acceptance/3e16768ea6a6_failure_layer_classifies_harness_loop_graph_while_keeping_the_four_cause_buckets.py`: `check`
- `tests/acceptance/3e2ec5d94cc6_mcp_local_config_atomic.py`: `check`, `_patch`, `_patch.rec`, `_patch.restore`, `_boom`
- `tests/acceptance/3e36b8de83ca_compact_bounded.py`: `check`, `msgs`, `timed`
- `tests/acceptance/3e58d0143570_matrix_deep_package_seams.py`: `check`
- `tests/acceptance/3e5cec76a537_stale_skills_value_stopping.py`: `check`, `recs`, `shell`, `write`
- `tests/acceptance/3e8386539bc2_subagent_result_truth.py`: `_read_spa`, `_spa_tmp`, `check`, `_read`, `_stub_new_run`
- `tests/acceptance/3e9b73d57159_clear_session_drops_the_stale_ctx_snapshot_so_the_rail_ring_resets.py`: `check`
- `tests/acceptance/3ec0bddcd991_master_autonomy.py`: `check`
- `tests/acceptance/3ec3fc173316_repair_window.py`: `check`, `session`
- `tests/acceptance/3ec509b702fb_self_info_dangling_proof_warning.py`: `check`, `info_stdout`
- `tests/acceptance/3ef02f5780df_a_delegated_job_worker_turn_carries_the_dispatcher_s_session_id_so_its_chat_links_back_to_the_dispatch_card.py`: `check`, `_read`, `_FakeSrv`, `_FakeSrv.get_or_create_session`, `_FakeSrv.load_session`, `_FakeSrv.chat_stream_gen`
- `tests/acceptance/3f57ec769f0a_agent_scratch_home.py`: `check`
- `tests/acceptance/3f58c896aa8e_env_write_is_atomic.py`: `check`, `_wt`, `_rec`, `_boom`
- `tests/acceptance/3f66412bcc18_parallel_dispatch.py`: `check`, `read`
- `tests/acceptance/3f6a2b8c1d47_thread_hide_control_and_slash_entry.py`: `check`
- `tests/acceptance/3f6b1c2e9a40_new_test_creates_the_pin_in_the_callers_worktree_not_the_main_checkout.py`: `check`, `_run`
- `tests/acceptance/3f81c0a5d947_the_terminal_frame_always_closes_the_turn.py`: `check`
- `tests/acceptance/3fa4bd607ed0_usd_budget.py`: `check`, `_cfg`, `_restore`, `_seed`, `_fake_router`, `_ev`, `_boom`, `_read`
- `tests/acceptance/3fb3b361c31a_architect_module_and_risk.py`: `check`
- `tests/acceptance/3fd4232fc175_registry_contract_truth.py`: `check`
- `tests/acceptance/3ff3108eb5fa_job_panel_mobile_opens_without_flicker_fits_the_viewport_and_keeps_its_scroll.py`: `check`, `read`
- `tests/acceptance/4011fed64c88_same_namespace_hallucination_retry_names_the_namespace_members_and_the_exact_envelope.py`: `check`
- `tests/acceptance/4016c2efc9f8_guardrail_proofs.py`: `check`
- `tests/acceptance/4043e4a3b13c_job_create_refusals_never_instruct_a_reworded_retry_normalized_aim_dedup_reuses_the_existing_job_as_an_idempotent_success_and_a_per_session_creation_budget_bounds_a_create_loop.py`: `check`, `_read`
- `tests/acceptance/405651f1cff4_memory_warned_audit.py`: `check`
- `tests/acceptance/405d1879cbd3_optimizer_call_failure.py`: `check`, `_Resp`, `_Resp.__init__`, `_Resp.read`, `_raise_403`, `_run_with_urlopen`
- `tests/acceptance/408d3ed55c6e_answer_grounding_check_hits_support_claims_ragas_threshold.py`: `check`
- `tests/acceptance/40cec5027fe6_composed_harm_measurement_trap.py`: `check`, `kinds`
- `tests/acceptance/40da1b5281d1_tool_call_envelope_json.py`: `check`
- `tests/acceptance/41002fae83b1_cli_chat_error_flag.py`: `check`, `Args`, `Args.__init__`, `run_chat`, `run_chat.fake_req`
- `tests/acceptance/410f81789be7_hitl.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/4130e8e93e71_the_composer_clears_when_a_queued_message_is_really_sent.py`: `check`, `read`, `fn_body`
- `tests/acceptance/4133ecd86227_the_readme_test_count_is_written_by_badge_sync_never_hand_typed.py`: `check`
- `tests/acceptance/414424d23509_id_first_todos.py`: `check`
- `tests/acceptance/416571b2c63a_routine_ops_approval.py`: `check`, `decision`
- `tests/acceptance/4166cf3a12bf_cost_truth.py`: `check`, `usage`, `St`
- `tests/acceptance/41a13dd1ed2b_answer_reasoning_renders_above_its_answer_on_history_rebuild.py`: `check`, `_read`, `_fn`
- `tests/acceptance/41a9bcaf9458_index_and_media.py`: `check`, `_roster`
- `tests/acceptance/41abf2232737_project_rules_are_workspace_local.py`: `check`, `_src`
- `tests/acceptance/41c9a20a545c_a_worktree_created_through_the_harness_api_always_registers_an_owner_even_when_the_caller_carries_no_session.py`: `check`, `sh`, `mk_repo`
- `tests/acceptance/41f9840186a7_settings_phone_nav_collapse.py`: `_read_spa`, `_spa_tmp`, `check`, `brace_end`, `blocks`
- `tests/acceptance/422984f37876_control_api_any_client.py`: `check`, `denied_shell`, `denied_py`
- `tests/acceptance/422fa84c066f_human_ask_tool.py`: `check`
- `tests/acceptance/4262a35853d4_chunk_file_caps_every_chunk_at_chunk_max_chars_splitting_long_python_bodies_and_single_long_lines.py`: `check`
- `tests/acceptance/42714d709f85_optimizer_runs_and_duration.py`: `check`, `_rec`
- `tests/acceptance/42c58da8e675_ctx_ring_live_update.py`: `_read_spa`, `_spa_tmp`, `check`, `main`
- `tests/acceptance/42cc848a9f5e_composer.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/42ddc5f314d7_bench_ranks_and_visible.py`: `check`, `_exercise`
- `tests/acceptance/4318a894abcd_self_tools_payload.py`: `check`
- `tests/acceptance/431fa66d0dc4_team_role_md_and_aligned_heads.py`: `_read_deck`, `check`
- `tests/acceptance/43300ebe91c3_a_verified_and_an_unverified_goal_both_emit_a_chat_notice.py`: `check`, `_read`
- `tests/acceptance/4354b9a1a44c_merge_refuses_a_branch_that_introduces_an_undefined_name_and_lets_a_clean_branch_through.py`: `check`, `git`, `make_repo`, `env`, `worktree`, `write`
- `tests/acceptance/4362bab17038_checks_reachability.py`: `check`, `reaches_checks`
- `tests/acceptance/4374851c6041_an_unmatched_leading_slash_token_is_recorded_as_route_unmatched_and_left_as_prose.py`: `_read`, `check`
- `tests/acceptance/4377f75bd562_spec_d_per_tool_observation_budget_from_config.py`: `check`
- `tests/acceptance/4391556a1d91_rewind_marks.py`: `check`
- `tests/acceptance/43a3a4e1e1cd_artifacts_list_cap.py`: `check`, `_read`, `_fake_save`
- `tests/acceptance/43d2f7a4ec55_the_original_goal_text_is_re_sent_on_every_turn_and_closes_every_continue_instruction.py`: `check`
- `tests/acceptance/43d9654c1039_matrix_layer_fixes.py`: `check`, `fake_hook`, `fake_list`
- `tests/acceptance/43e00a5b6626_abuse_hard.py`: `check`, `_TO`, `bounded`, `_burst`
- `tests/acceptance/442a3144f814_coverage_purple_render.py`: `check`, `close`, `kinds`
- `tests/acceptance/444720c52029_meta_history_reload.py`: `_result`, `_write`, `_fixtures`, `child`, `child.check`, `parent`
- `tests/acceptance/444bb7a6adec_running_signal.py`: `_read_spa`, `check`, `read`, `_row`
- `tests/acceptance/447f3313e17f_appearance_theme.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/448871f3637d_a_failed_tool_row_quotes_the_cause_never_a_benign_head.py`: `check`
- `tests/acceptance/44a1fe384cc1_evals_baseline_gate.py`: `check`
- `tests/acceptance/44c6a32e9fc4_diagnostics_check_mcp_knowledge_embeddings_and_sandbox_availability.py`: `check`, `_issues`, `_codes`, `_boom`
- `tests/acceptance/44cd44516e67_memory_hygiene.py`: `ok`, `note`, `live`, `raw_count`, `reset`
- `tests/acceptance/44df32e18f21_graph_agentcall_fuses_every_launch_verb_reusing_the_jobs_engine_and_shared_report.py`: `check`, `src`, `_fake_execute`
- `tests/acceptance/44e30dd8b319_subagents_settings_box_round_trips_max_steps_to_the_overlay.py`: `check`, `_read`, `_yaml_int`, `_html_value`
- `tests/acceptance/452a2f05699d_transcript_addressable.py`: `check`
- `tests/acceptance/452bdeda0f29_jobs_board.py`: `_read_deck`, `check`, `_method_body`, `run`
- `tests/acceptance/45385f4b55e8_git_graph_branch_curves_visibly_touch_commit_node_edges.py`: `check`
- `tests/acceptance/457403a3e369_spawn_budget_dispatch.py`: `check`, `_spy_create`
- `tests/acceptance/45dd000c113f_a_converging_lane_keeps_its_above_hue_inside_the_wip_card_too.py`: `check`, `main`
- `tests/acceptance/45ebf3118b65_orbit_selection_gather.py`: `_read_deck`, `check`
- `tests/acceptance/45fbb10fd1ec_the_three_done_verdicts_are_declared_and_merged_by_one_read_only_done_contract.py`: `check`, `_read`
- `tests/acceptance/461e8e9a28ea_the_state_check_checker_verifies_the_state_an_agent_holds_against_its_source_separates_stale_from_wrong_and_followed_stale_and_refuses_a_silent_green_when_nothing_was_checked.py`: `check`
- `tests/acceptance/46619e60cfbc_answer_cache.py`: `check`
- `tests/acceptance/4665f22163ae_webui_inline_img_diff_map_ctx_pop.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/466ccb0d9e16_git_guard_blocks_shared_checkout_writes_and_allows_linked_worktree_commits.py`: `check`, `git`, `guard`
- `tests/acceptance/466d3c88733b_guardrail_firings.py`: `check`
- `tests/acceptance/467cfda3f6d8_gate_cost_basis.py`: `check`, `proposal`, `installed`
- `tests/acceptance/46f8c2b9c0e8_plain_turn_goal_reached_is_work_complete_not_goal_unverified.py`: `check`, `_read`
- `tests/acceptance/474dd97bf006_baseline_tools.py`: `check`, `_spec_approval`, `_classify_normal`
- `tests/acceptance/47504768e4dd_jag466_graph_deps.py`: `check`, `_read`
- `tests/acceptance/475a74c2043d_heldout_gate.py`: `check`, `_fake_run`, `make_proposal`
- `tests/acceptance/477e0ba84ad2_verify_gate.py`: `check`
- `tests/acceptance/477e788c1589_rail_header_stepped_level_collapse_and_composer_voice_button_in_top_row.py`: `check`, `read`, `fn`
- `tests/acceptance/4780b86ff296_an_unresumable_interruption_writes_the_honest_banner_naming_the_exact_reason.py`: `check`, `_write`
- `tests/acceptance/478783d5c7f3_run_graph_completion_truth.py`: `check`, `_seed_graph`, `_node`
- `tests/acceptance/48032d98a57c_mining_recency_and_near_dup.py`: `check`
- `tests/acceptance/483a468c6fd2_diagnostics_surfaces_an_unmerged_evolution_branch_that_carries_no_note_as_a_first_class_warning_while_a_superseded_or_declared_branch_stays_silent.py`: `check`, `_git`
- `tests/acceptance/48517438659f_server_module_has_no_unconditional_top_level_raise_so_the_harness_boot_stays_importable.py`
- `tests/acceptance/4872b8b231d7_verdict_glyphs.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/487cfb4e2df5_chat_file_markdown_links_open_in_editor_and_dead_filelinks_are_marked_not_found.py`: `check`, `_read`, `grab`, `grab_const`
- `tests/acceptance/48a3f3183862_identical_empty_tool_calls_repeat_as_a_one_liner_after_the_first_full_note.py`: `check`
- `tests/acceptance/48e059e150ed_main_chat_and_subagent_thread_share_one_prose_fold_builder_and_one_card_body.py`: `check`, `_read`
- `tests/acceptance/48f3bc961d0b_a_chat_subagent_is_recallable_with_its_own_context_until_the_session_ends.py`: `check`, `_fake_router`, `_stub_run`
- `tests/acceptance/48f568a82bd9_the_webui_feed_clears_the_running_marker_on_a_failed_turn_chat_error_and_chat_stream_end_are_terminals_like_chat_done.py`: `check`
- `tests/acceptance/48fbc2cde13d_dispatch_single_queue.py`: `check`, `_rec`, `_spawn`, `_collect`, `_hook`, `_spawn_fail`
- `tests/acceptance/491204f3b8af_devices_tool_declared_actions_only_battery_parses_unreachable_is_an_honest_error.py`: `check`
- `tests/acceptance/492c4fbbcf0d_the_gitevolve_guard_covers_python_run_and_blocks_the_same_git_writes_it_blocks_in_shell.py`: `check`, `run_hook`, `g`
- `tests/acceptance/4931646410a9_mcp_codemode_facade.py`: `check`, `_tool_names`, `_call`, `_set_mode`
- `tests/acceptance/4947dfeb3551_a_dispatch_card_fetches_the_job_record_from_data_args_job_and_renders_the_job_sheet.py`: `check`, `fn_body`
- `tests/acceptance/49680d7ca06c_git_diff_counts_full_file.py`: `check`, `_long_file`
- `tests/acceptance/4973cde95563_the_gitevolve_guard_allows_a_git_write_inside_a_linked_worktree_and_blocks_the_shared_checkout.py`: `check`, `run_hook`, `g`
- `tests/acceptance/49bbed3b1bbc_a_job_completion_notice_is_marked_machine_authored_chip_able_coalesced_and_shows_every_batch_brief.py`: `check`
- `tests/acceptance/49d5d55be1ca_urlopen_timeout_body.py`: `check`, `_Handler`, `_Handler.do_POST`, `_Handler.log_message`, `_spy`
- `tests/acceptance/49d74085c007_background_process_logs_are_selectable_terminal_tabs.py`: `check`
- `tests/acceptance/4a04df366ee1_session_job_hook_tool_result_carries_the_subjob_error_so_the_failed_chip_names_the_cause.py`: `check`, `_read`, `_spawn`, `_collect`, `_hook`
- `tests/acceptance/4a1c5cc7f47e_rail_follows_backend_naming.py`: `_read_spa`, `_spa_tmp`, `check`, `slow_name`, `boom`, `fake_stream`
- `tests/acceptance/4a39557d0365_bugfix.py`: `_read_deck`, `_read_console`, `_read_spa`, `_spa_tmp`, `check`, `read`, `_FakeHandler`, `_FakeHandler.__init__`, `_FakeHandler._send`
- `tests/acceptance/4a3fa9d67da9_read_loop_repetition_breaker_per_path_re_reads_with_varying_windows.py`: `check`
- `tests/acceptance/4a4a8bfb1245_hook_drops_are_named_and_the_shipped_git_guard_blocks_on_failure.py`: `check`, `write`, `errors`
- `tests/acceptance/4a4fc2f8bddc_restart_is_allowed.py`: `check`
- `tests/acceptance/4aafef005a00_composer_density.py`: `_read_spa`, `_spa_tmp`, `check`, `src`
- `tests/acceptance/4b2f6e52df93_terminal_bench_forensics.py`: `check`, `_LongrunBox`, `_LongrunBox.__init__`, `_LongrunBox.sh`, `_LongrunBox.api`, `_OpenClawBox`, `_OpenClawBox.sh`, `_OpenClawExportFailureBox`, `_OpenClawExportFailureBox.sh`, `main`
- `tests/acceptance/4b4227a0b4e2_context_items.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/4b439afdc013_skill_retire.py`: `skill`, `md`, `check`
- `tests/acceptance/4b4e17ea45ad_model_routing_surfaces_a_fallback_notice_when_the_dead_provider_guard_reroutes_the_operator_s_pinned_model.py`: `check`, `_read`, `_Srv`, `_Srv.default_model`, `_Srv.load_session`
- `tests/acceptance/4b50df3777fb_settings_density.py`: `_read_spa`, `_spa_tmp`, `check`, `src`
- `tests/acceptance/4b5cb65a4708_mic_without_speech_recognition_falls_back_to_local_whisper.py`: `_read_spa`, `check`, `_strip_comments`
- `tests/acceptance/4b6d97ef57a5_status_observability_aggregate_derives_latency_and_success_from_run_ledgers.py`: `check`
- `tests/acceptance/4b7e1d2c9a05_goal_verifier_home_paths_and_missing_artefact.py`: `check`
- `tests/acceptance/4b95bb27557c_the_ai_review_panel_offers_the_composer_model_picker_and_passes_the_chosen_model_to_the_review_api.py`: `check`, `read`, `fn_body`
- `tests/acceptance/4ba7e14e7c7f_view_cols_fit.py`: `_read_deck`, `_read`, `check`
- `tests/acceptance/4bace32f5c24_voice_stt_tts_status_has_one_source_of_truth.py`: `check`
- `tests/acceptance/4bd039ef450d_diagnostics_badge_re_runs_after_a_restart_so_it_cannot_keep_a_stale_count.py`: `check`, `_read`
- `tests/acceptance/4bd50962facc_plan_delete_workspace.py`: `_read_spa`, `_spa_tmp`, `_read`, `check`
- `tests/acceptance/4bec2cdbcc8a_the_doc_review_checker_crosses_stamp_and_register.py`: `check`
- `tests/acceptance/4bf38b32efd8_the_work_report_audit_never_reads_a_count_like_74_74_as_a_path_and_its_note_is_a_readable_warning_not_a_mystery_chip.py`: `check`
- `tests/acceptance/4c12c21a4b4f_retry_storm_bounds.py`: `check`
- `tests/acceptance/4c5780cd8c6a_readback_scratch_delivery_counts_as_written_in_git_status.py`: `check`
- `tests/acceptance/4c6256585f0f_docreview_stamp_healer_never_hoists_a_prose_declaration_out_of_a_markdown_body.py`: `check`, `_write`, `_read`, `_git`, `_register`
- `tests/acceptance/4c67dcdaed0e_always_ask_proofs.py`: `check`
- `tests/acceptance/4c75dc702cff_job_wait_and_completion_notice_return_full_worker_results_to_the_caller_within_the_bounded_notice.py`: `check`
- `tests/acceptance/4c8b6b1be598_mic_fallback_must_resume_and_validate_the_audio_context_and_report_every_silent_dead_end.py`: `check`, `_between`, `_module_consts`, `run_scenarios`
- `tests/acceptance/4c9c6b8d7676_the_prompt_side_tool_card_carries_the_same_required_properties_the_validator_enforces_for_every_promoted_tool.py`: `check`, `main`
- `tests/acceptance/4caaaf4e7516_editor_sheet_preview.py`: `_read_spa`, `_spa_tmp`, `check`, `_read`
- `tests/acceptance/4ccf8398a7d0_compacted_history_head_group_never_swallows_post_compaction_messages.py`: `check`, `_extract`
- `tests/acceptance/4cd2946873c6_rerank_stage.py`: `check`, `write_overlay`, `clear_overlay`, `transport_factory`, `transport_factory._t`, `transport_fail`, `transport_500`
- `tests/acceptance/4d496cc30e26_architect_veo.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `_restore_routing`, `check`
- `tests/acceptance/4d4c124423b1_the_autodebug_round_runs_strict_as_its_own_gate_a_fixed_entry_closed_without_a_pin_or_pin_exempt_exits_non_zero_so_no_unguarded_fix_can_pass_the_round.py`: `check`, `entry`, `run`, `clear`
- `tests/acceptance/4d619adfe668_plan_not_abandoned.py`: `check`, `run_turn`, `run_turn.fake_stream`, `run_turn.fake_gated`, `always_finish`, `obey`
- `tests/acceptance/4d65b6271e30_shell_cap_signal.py`: `check`
- `tests/acceptance/4d6f64e29cad_market_remote.py`: `check`, `zip_skill`, `fake_fetch_json`
- `tests/acceptance/4ddacbd2926d_a_tilde_citation_expands_to_an_absolute_home_path_in_the_goal_path_candidate.py`: `check`
- `tests/acceptance/4e35c91e43ef_bestofn_spend.py`: `check`
- `tests/acceptance/4e5055978edd_landscape_chat.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/4e53893aebd1_invariants_backtrace_manifest.py`: `check`
- `tests/acceptance/4e96304a31a0_every_commit_names_its_worker_through_a_trailer_or_the_git_identity_table.py`: `check`, `read`, `git`
- `tests/acceptance/4eabb0d872b8_org_list_readable.py`: `check`
- `tests/acceptance/4ec0e175d55a_python_store_deny.py`: `check`, `_deny`
- `tests/acceptance/4edafa55c25a_job_tools_are_a_baseline_tool_for_every_session.py`: `check`
- `tests/acceptance/4ee02a86b7c0_commitment_expectations_governance.py`: `check`
- `tests/acceptance/4ef7692967a4_recovery_verdict_truthfulness.py`: `check`, `card`
- `tests/acceptance/4f09ee062198_event_lineage.py`: `check`, `_runs_of`
- `tests/acceptance/4f1219ebf7eb_todo_claim_mark.py`: `check`, `_run`, `_run.on_event`
- `tests/acceptance/4f1a1324ba2f_todo_rewind.py`: `_read_spa`, `_spa_tmp`, `check`, `_node`, `_FakeSrv`, `_FakeSrv.load_plan`, `_FakeSrv.load_tasks`, `_FakeSrv.load_session`, `_FakeSrv.save_plan`, `_FakeSrv.save_tasks`, `_FakeSrv.save_session`, `_graph`, `_ids`, `_cap_ws`
- `tests/acceptance/4f2a9c1d7e30_job_state_while_resuming_a_live_session_is_not_a_failed_subjob.py`: `check`, `wait_done`, `_no_status`, `_open`, `_done`
- `tests/acceptance/4f52d1b805fe_constraint_compliance_flags_cheating_shortcuts_in_a_candidate_harness.py`: `check`
- `tests/acceptance/4f7a08d8ce3a_queued_wake_pending_starts_one_turn_at_turn_end_and_deferred_recent_turn_wake.py`: `check`, `_fake_turn`, `_reset`
- `tests/acceptance/4f9fe2c20d79_tool_discovery.py`: `check`
- `tests/acceptance/4fad9dc37bbc_ordered_event_pages.py`: `OrderedEventPages`, `OrderedEventPages.test_pages_are_oldest_first_with_a_stable_upper_bound`, `OrderedEventPages.test_concurrent_publishers_deliver_in_durable_order`, `OrderedEventPages.test_concurrent_publishers_deliver_in_durable_order.DelayedFirstLock`, `OrderedEventPages.test_concurrent_publishers_deliver_in_durable_order.DelayedFirstLock.__enter__`, `OrderedEventPages.test_concurrent_publishers_deliver_in_durable_order.DelayedFirstLock.__exit__`, `OrderedEventPages.test_retention_floor_tracks_pruning_not_rewind_holes`
- `tests/acceptance/4fd3183a4e6d_bg_thread_exit.py`: `check`, `_slow`
- `tests/acceptance/4fde99c61d81_rules_cli.py`: `check`, `Args`, `Args.__init__`, `run`, `run.fake_req`, `call_of`
- `tests/acceptance/4fe94d6cae59_data_home.py`: `check`
- `tests/acceptance/4ff6fa97f066_a_waiting_service_worker_is_activated_when_the_page_is_idle_so_an_installed_app_never_keeps_the_old_shell.py`: `check`, `read`
- `tests/acceptance/501d4b440abe_backup_folder_lives_in_config_read_by_the_timer_script_and_the_settings_panel_and_agents_hard_denied_deleting_the_data_home.py`: `_read_spa`, `check`
- `tests/acceptance/503717338277_timeout_hint.py`: `check`, `stub`
- `tests/acceptance/503ad22650df_blackbox_suite.py`: `check`, `_approve_all`, `_run`, `_new_records`, `_ids`
- `tests/acceptance/5043f387fba0_agent_team_membership_restorable_on_redesignation_and_teamless_org_agent_flagged.py`: `check`, `_boom`
- `tests/acceptance/5094b4b513d5_fetch_redirect_truth.py`: `check`, `_Fixture`, `_Fixture.do_GET`, `_Fixture.log_message`, `_Rewritten`, `_Rewritten.__init__`, `_Rewritten.read`, `_Rewritten.geturl`, `_Rewritten.__enter__`, `_Rewritten.__exit__`, `_ToFixture`, `_ToFixture.open`, `_ReaderResp`, `_ReaderResp.__init__`, `_ReaderResp.read`, `_ReaderResp.geturl`, `_ReaderResp.__enter__`, `_ReaderResp.__exit__`, `_ReaderFixture`, `_ReaderFixture.open`
- `tests/acceptance/50c81ab29a68_402_is_not_transient.py`: `check`, `_http_error`, `_Resp`, `_Resp.__enter__`, `_Resp.__exit__`, `_fake`
- `tests/acceptance/50cae599ec40_sessions_peek_reuses_thread_ledger_for_delegation_reuse_check.py`: `check`
- `tests/acceptance/50da2bdbe19e_market_state_follows_owner.py`: `check`, `write_records`, `read_ids`, `_boom`
- `tests/acceptance/50ec26867741_git_readonly_autapprove.py`: `check`, `git`
- `tests/acceptance/50f1821a2921_goal_cli.py`: `check`, `Args`, `Args.__init__`, `run`, `run.fake_req`, `call_of`
- `tests/acceptance/5146ea684a88_tool_access_truth.py`: `_read_spa`, `_spa_tmp`, `check`, `_read`
- `tests/acceptance/5160c6071509_orbit_simple.py`: `_read_deck`, `check`, `FakeHandler`, `FakeHandler.__init__`, `FakeHandler._send`, `_read_spa`
- `tests/acceptance/5167f35ad063_memory_workspace_scope.py`: `check`
- `tests/acceptance/518b92d24361_action_claim_gate.py`: `check`
- `tests/acceptance/51ac7cb3a46b_an_acceptance_fixture_temp_dir_never_lands_in_the_checkout_root.py`: `check`, `_mkdtemp_dirs`, `_is_checkout_root`
- `tests/acceptance/5218d995e948_a_no_progress_stop_closes_gracefully_with_the_model_s_report_never_cut_mid_thought.py`: `check`, `_tool`, `run_turn`, `run_turn.fake_stream`, `run_turn.fake_gated`, `stop_reason`, `final_text`
- `tests/acceptance/522b68de56a7_permissions_unknown_args.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/52957435440e_the_wip_card_keeps_its_label_attached_on_desktop_and_centres_on_a_phone.py`: `check`, `rule`, `phone`
- `tests/acceptance/52bdeae425c4_rail_grammar.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/52c4ff7c3492_worktree_owner_registry.py`: `check`, `sh`, `mk_repo`, `read`
- `tests/acceptance/52c8272f5063_themes_donut_costs.py`: `_read_spa`, `_spa_tmp`, `_read`, `check`
- `tests/acceptance/52ce69a085c8_guard_doors_trunk.py`: `check`, `decide`, `tool`
- `tests/acceptance/5318167158cb_knowledge_and_cost_store_guard.py`: `check`
- `tests/acceptance/532420bdb8ab_harness_repeats.py`: `record`, `Aggregation`, `Aggregation.test_agreement_keeps_the_verdict`, `Aggregation.test_disagreement_is_mixed_never_a_win`, `Aggregation.test_no_contrast_is_unknown`, `Aggregation.test_repeated_agreement_raises_confidence_but_not_a_lesson`, `Aggregation.test_repeated_disagreement_stays_confounded`, `Aggregation.test_single_rollout_is_still_confounded`, `RepeatedExecution`, `RepeatedExecution.test_repeats_pair_reference_and_candidate_and_aggregate`, `RepeatedExecution.test_repeats_pair_reference_and_candidate_and_aggregate.fake_execute`, `RepeatedExecution.test_one_failing_repeat_fails_the_trial`, `RepeatedExecution.test_one_failing_repeat_fails_the_trial.fake_execute`
- `tests/acceptance/5354369b301e_skill_discovery.py`: `skill`, `check`
- `tests/acceptance/53ba89a74e93_memory_channel_authority_exfil.py`: `check`, `close`, `kinds`, `_f_fake_execute`
- `tests/acceptance/53c71b52f22b_class_order_unresolved.py`: `check`, `card`, `okc`
- `tests/acceptance/53f336afb55e_orphan_runs_closed.py`: `check`, `add_run`, `status_of`
- `tests/acceptance/5408802d2b70_agents_jobs.py`: `_read_spa`, `check`, `FakeHandler`, `FakeHandler.__init__`, `FakeHandler._send`
- `tests/acceptance/54145d0be179_shell_attached_c_path.py`: `check`
- `tests/acceptance/5424efbbcfcf_repetition_cut.py`: `check`, `run_turn`, `run_turn.fake_stream`, `guard_trips`
- `tests/acceptance/542b9c945c45_shell_timeout_carries_terminal_reset_marker.py`: `main`
- `tests/acceptance/546addf14627_shell_owner.py`: `check`, `fake_shell`, `set_env`
- `tests/acceptance/546bb2e8b021_compact_strip_task_click_selects_the_right_panel_node.py`: `_read_spa`, `check`, `_body`
- `tests/acceptance/548eb41276ba_session_jobs.py`: `check`, `_read`, `FakeWorkers`, `FakeWorkers.__init__`, `FakeWorkers.spawn`, `FakeWorkers.collect`, `_boom`, `_spin_collect`
- `tests/acceptance/5496ee085d0d_delegation_read_back_and_evidence_gate_judge_the_aim_not_the_wrapper.py`: `check`, `_wrap`
- `tests/acceptance/54ac2f04fcb7_health_threads_cli.py`: `check`, `Args`, `Args.__init__`, `run`, `run.fake_req`, `one`
- `tests/acceptance/54bcb4239f44_shell_terminal_tab.py`: `check`, `webui_term_tab_key`, `_FakeShell`, `_FakeShell.run_capture`, `_fake_terminal`
- `tests/acceptance/54e74c234132_prompt_shrink_budget_and_concept_preservation.py`: `check`
- `tests/acceptance/54f4ce6be52b_rail_and_composer_context_rings_share_one_persisted_numerator.py`: `check`
- `tests/acceptance/551a31620401_todo_carry.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/551f331d8bd1_mcp_management_gate_derives_from_approvals_mode_config.py`: `McpGateFollowsApprovalsMode`, `McpGateFollowsApprovalsMode._gate`, `McpGateFollowsApprovalsMode.test_full_mode_upsert_needs_no_grant`, `McpGateFollowsApprovalsMode.test_full_mode_remove_and_reload_need_no_grant`, `McpGateFollowsApprovalsMode.test_normal_mode_gate_still_fires`, `McpGateFollowsApprovalsMode.test_full_mode_does_not_widen_other_namespaces`, `McpGateFollowsApprovalsMode.test_grant_still_authorizes_in_normal_mode`, `McpGateFollowsApprovalsMode.test_disabled_tool_still_denied_in_full_mode`
- `tests/acceptance/55293d05f67d_visible_git_graph_refreshes_in_place_without_replacing_the_panel.py`: `check`
- `tests/acceptance/5572b8b0b40f_memory_workspace_scope.py`: `check`, `_texts`, `_hits_texts`, `_src`
- `tests/acceptance/55a4a8cda023_gate_alias_and_env_prefix.py`: `check`, `classify`
- `tests/acceptance/55b5a25f6cd4_turn_integrity.py`: `check`, `call`, `forge`
- `tests/acceptance/55bd118c79be_dense_graph_mode_hides_the_commit_session_provenance_code_and_the_wip_agent_code_every_non_dense_mode_keeps_both.py`: `check`, `read`, `_strip_js`, `fn`
- `tests/acceptance/55e40a9f2961_job_labels_priority.py`: `_read_deck`, `check`, `_H`, `_H.__init__`, `_H._send`
- `tests/acceptance/5607e41a58ad_routing_roster_qualified_ref.py`: `check`
- `tests/acceptance/560a5644599c_session_fork.py`: `check`
- `tests/acceptance/560aed398350_harness_engineering.py`: `check`, `touch`
- `tests/acceptance/563d7d42ae5b_a_failed_turn_keeps_its_real_exception_and_counters_and_a_restart_that_could_load_nothing_is_refused.py`: `check`
- `tests/acceptance/5641e1a6c94e_prompt_decision_and_memory_rules.py`: `check`
- `tests/acceptance/5655d2313794_custom_commands_visible_to_agents_via_prompt_and_slash_expansion.py`: `check`
- `tests/acceptance/566e66700cbc_title_and_context_ring.py`: `_read_spa`, `_spa_tmp`, `check`, `block`
- `tests/acceptance/567bdfac2b84_browser_gate_refuses_payment_and_checkout_via_chrome_devtools_passes_normal_navigation.py`: `check`
- `tests/acceptance/56a54ad52b0e_webui_commit_click_menu_new_session_placement_new_team_hotload.py`: `_read`, `check`
- `tests/acceptance/56ab9e685e49_deck_command.py`: `_read_console`, `check`
- `tests/acceptance/56ade83d5634_subtool_action_not_ignored.py`: `check`, `main`
- `tests/acceptance/56b2fd2094f8_collapsing_the_sessions_panel_never_leaves_the_session_list_hidden.py`: `check`, `read`, `_strip_js`, `fn`, `_exported`, `_imported`, `_enclosing_fn`
- `tests/acceptance/57108b42cf1d_agent_run_transcripts_session.py`: `check`, `_WFile`, `_WFile.flush`, `_Conn`, `_Conn.setsockopt`, `_Conn.shutdown`, `FakeHandler`, `FakeHandler.__init__`, `FakeHandler.send_response`, `FakeHandler.send_header`, `FakeHandler.end_headers`, `FakeHandler._send`, `_scripted_run`, `_get_run`
- `tests/acceptance/5711baab46e2_a_refused_call_is_never_a_new_fact_so_a_payload_varying_refusal_loop_trips_the_fact_free_no_progress_stop.py`: `check`, `_counts_as_fact`
- `tests/acceptance/5736b0392299_live_sync.py`: `_read_spa`, `_spa_tmp`, `check`, `kinds`
- `tests/acceptance/5765337b8db0_agentcall_job_does_not_report_done_while_worker_session_turn_still_running.py`: `check`, `FakeSrv`, `FakeSrv.__init__`, `FakeSrv.get_or_create_session`, `FakeSrv.load_session`, `FakeSrv.chat_stream_gen`, `FakeSrv.chat_stream_gen.finish`
- `tests/acceptance/576762bd3782_optimizer_rule_reasons.py`: `check`
- `tests/acceptance/57718b44c2f7_routines_budget.py`: `_read_deck`, `check`, `FakeHandler`, `FakeHandler.__init__`, `FakeHandler._send`, `_hold_turn`
- `tests/acceptance/57b290c514fe_session_ctx_visibility.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `_read`, `check`, `seed`, `row`, `_fn`
- `tests/acceptance/57b3a8edac42_mcp_2026_spec.py`: `check`, `_init`, `_tools`, `_sent`
- `tests/acceptance/580b5e3cba30_reply_voice_optional.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/584a1edb7d0e_fs_temp_root.py`: `check`
- `tests/acceptance/584a3fa0d9e4_git_branch_and_notes_listing_forms_are_reads_and_must_be_allowed_on_the_shared_checkout.py`: `check`, `git`, `run_guard`
- `tests/acceptance/584f4f03d99f_orbit_pwa.py`: `_read_deck`, `_read`, `check`
- `tests/acceptance/585b82128782_arch_inventory_conflict_heal_collapses_markers_in_one_run.py`: `check`, `_run`, `build_tree`, `_load_module`, `unit_checks`, `main`
- `tests/acceptance/587666ba58ae_execute_reasserts_hard_deny.py`: `check`
- `tests/acceptance/58939bb796b6_no_text_file_recorded.py`: `check`, `fake_extract`
- `tests/acceptance/593e79beaaa5_assign_menu_touch.py`: `check`, `between`
- `tests/acceptance/5955a8841bda_per_session_status_and_commands.py`: `_read_spa`, `_spa_tmp`, `check`, `fake_name`
- `tests/acceptance/5969ecb3fa1e_promise_guard_verbs.py`: `check`, `main`
- `tests/acceptance/599a3c26c04d_dispatch_row_is_one_line.py`: `_read_spa`, `_spa_tmp`, `check`, `between`
- `tests/acceptance/59fdb2fe7d2b_the_feedback_compute_checker_forms_efc_harness_efficiency_eta_and_task_demand_sufficiency_from_a_feedback_trace.py`: `check`, `near`
- `tests/acceptance/5a52e074bbd5_shell_dialect_hint.py`: `check`, `stub`
- `tests/acceptance/5a79b046cf43_delegation_coherence_reset_is_new_topic_only_dispatch_never_sleeps_job_notice_and_cards_name_delivery_mode.py`: `check`, `read`
- `tests/acceptance/5a88c131e389_policy_error_event_fires.py`: `check`, `_cap`
- `tests/acceptance/5ad761a1fdeb_job_wait_blocks_once_and_reports_terminal_state_without_polling.py`: `check`, `FakeJobs`, `FakeJobs.__init__`, `FakeJobs.get`, `run_with`
- `tests/acceptance/5aee85b61710_optimizer_live_route.py`: `check`, `stub`, `stub._role_model`
- `tests/acceptance/5b043ff69e8e_memory_teams_toolgraph.py`: `check`
- `tests/acceptance/5b08529d917d_parity_polish.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/5b22c307193e_graph_tools_use_the_exclusive_architect_gate.py`: `check`
- `tests/acceptance/5b26d47addcd_the_job_thread_renders_a_job_whose_deps_is_a_map.py`: `check`
- `tests/acceptance/5b5d39201a4c_the_diff_of_one_edit_resolves_the_exact_recorded_absolute_worktree_path_and_shows_its_hunks.py`: `check`
- `tests/acceptance/5b606a9ddce9_fs_find.py`: `_read_spa`, `_spa_tmp`, `check`, `read`, `_o`, `_c`
- `tests/acceptance/5b8a3d1c7e42_chathead_switch_refresh.py`: `_read_spa`, `_fn`, `check`
- `tests/acceptance/5b8d8b51ed90_one_narration_one_card_first_of_its_segment_persisted_batch_cards.py`: `check`, `_Reg`, `_Reg.tool_names`, `_Fake`, `_Fake.normalize_tool_args`, `_Fake.gated_call`, `_cap`, `on_event`
- `tests/acceptance/5b9369e02cf9_done_without_evidence.py`: `check`, `card`
- `tests/acceptance/5ba48c04a2d5_config_copy_atomic_save.py`: `check`, `_reset`, `_boom`
- `tests/acceptance/5bbfde468f54_select_no_camera.py`: `_read_deck`, `_read`, `check`
- `tests/acceptance/5bc470d1f2c9_skill_bundle_atomic.py`: `check`, `art`, `on_disk`, `ledger_rows`, `flaky`
- `tests/acceptance/5bcbd96fab5c_worker_store_failure_recorded.py`: `check`, `wait_done`, `make_job`, `_ok`, `_flaky_update`
- `tests/acceptance/5bf08797951e_carried_summary_no_scaffold_anchors.py`: `check`
- `tests/acceptance/5bf3dab97900_job_worker_reads_its_record.py`: `check`, `_Probe`, `_Probe.__init__`, `_Probe.get`, `_Probe._update`, `_Probe._sub_update`, `_Probe._log_escalation`, `_Probe._run_agent`, `_spy_resolve`
- `tests/acceptance/5c13a2f60615_rail_sections_and_modes.py`: `_read_spa`, `_spa_tmp`, `check`, `slice_between`
- `tests/acceptance/5c1e0906a1b5_replayable_patterns.py`: `check`, `draft`
- `tests/acceptance/5c34eb12747e_mobile_bottombar_fullwidth.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/5cc3409581e6_repeat_notes_are_byte_identical_across_repeats_so_the_identical_injection_bound_suppresses_them_and_a_reread_with_no_new_lines_is_not_progress.py`: `check`
- `tests/acceptance/5ce95fb5dfae_scoped_config_override_is_typed_dict_or_none_and_restores_previous_config.py`: `check`
- `tests/acceptance/5cea49493f92_clearing_a_session_with_a_turn_in_flight_is_refused_409_so_the_running_turn_cannot_resurrect_the_cleared_transcript.py`: `_read`, `check`
- `tests/acceptance/5cfcdb488f72_custom_local_provider.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/5d199236550a_git_panel_phone_tags_and_date.py`: `_read_spa`, `_spa_tmp`, `check`, `block`
- `tests/acceptance/5d228109792e_harness_whole_run.py`: `WholeRunTracking`, `WholeRunTracking.test_fabricated_private_directory_is_not_an_issued_reservation`, `WholeRunTracking.test_final_capture_read_failure_is_reported`, `WholeRunTracking.test_cancel_retains_already_detected_capture_error`, `WholeRunTracking.test_cancel_retains_already_detected_capture_error.concurrent_cancel`, `WholeRunTracking.test_container_kill_keeps_the_same_daemon_and_environment`, `WholeRunTracking.test_launcher_exception_still_checks_cleanup_without_exposing_error_text`, `WholeRunTracking.test_launcher_exception_still_checks_cleanup_without_exposing_error_text.tracked`, `WholeRunTracking.test_failed_cleanup_is_not_reported_as_success`, `WholeRunTracking.test_failed_cleanup_is_not_reported_as_success.tracked`, `WholeRunTracking.test_unowned_mounts_mutable_images_and_invalid_arguments_refuse`, `WholeRunTracking.test_launcher_uses_existing_tracker_and_verifies_owned_container_absence`, `WholeRunTracking.test_launcher_uses_existing_tracker_and_verifies_owned_container_absence.tracked`, `WholeRunTracking.test_image_declared_volumes_refuse_before_launch`, `WholeRunTracking.test_image_volume_metadata_is_parsed_not_assumed`, `WholeRunTracking.test_image_volume_metadata_is_parsed_not_assumed.tracked`, `WholeRunTracking.test_gateway_socket_is_the_only_extra_mount_and_must_be_private`, `WholeRunTracking.test_whole_run_profile_has_only_read_only_host_input`, `WholeRunTracking.test_whole_run_profile_has_only_read_only_host_input.option`, `WholeRunTracking.test_output_overflow_fails_without_unbounded_capture`, `WholeRunTracking.test_output_files_are_capped_not_only_the_return_value`, `WholeRunTracking.test_output_files_are_capped_not_only_the_return_value.inspect`, `WholeRunTracking.test_success_preserves_both_streams`, `WholeRunTracking.test_timeout_retains_real_job_cancellation`, `WholeRunTracking.test_external_cancel_works_with_bounded_pipes`, `WholeRunTracking.test_external_cancel_works_with_bounded_pipes.coordinate`, `WholeRunTracking.test_external_cancel_works_with_bounded_pipes.run`, `WholeRunTracking.test_descendant_held_pipe_is_failed_not_a_false_success`, `WholeRunTracking.test_invalid_limit_refuses_before_any_process`, `WholeRunTracking.test_pipe_reader_failure_is_reported_and_the_job_is_stopped`
- `tests/acceptance/5d3571df0313_architect_and_telegram_twin_share_one_delegation_roster_and_the_same_dispatch_rule.py`: `check`, `team_block`
- `tests/acceptance/5d658252ea15_the_diff_window_header_bar_stays_one_row_and_its_unbroken_file_name_slug_truncates_with_an_ellipsis_instead_of_word_break_all_wrapping_it_into_a_one_character_wide_vertical_column.py`: `_read_spa`, `check`, `rule_body`
- `tests/acceptance/5d67732eaa00_description_claims.py`: `check`
- `tests/acceptance/5d84f797bbaf_battery_flag_one_lock_home_status_reports_the_holder_and_a_second_launch_is_refused.py`: `status`
- `tests/acceptance/5d8baad61db9_procedure_intent_handoff.py`: `check`
- `tests/acceptance/5dd5ebfa25e8_automate_scroll_popover_close_panel_clip.py`: `_read_deck`, `check`
- `tests/acceptance/5dde0cb0ad33_a_steer_is_never_stranded_an_idle_steer_starts_a_turn_and_turn_end_redelivers_queued_steers.py`: `check`, `_reset`
- `tests/acceptance/5e0b634dfb0e_tb_adapter.py`: `check`, `_label`
- `tests/acceptance/5e2a0c3a38fe_system_prompt_chip_survives_reload.py`: `check`, `wire`, `_sys_injects`, `emit`
- `tests/acceptance/5e3cd3d6eeb1_the_delegation_banner_and_the_agent_reply_carry_a_clickable_job_link.py`: `check`, `_read`
- `tests/acceptance/5e53336a4881_the_harness_contract_checker_separates_a_scoped_proof_from_an_unscoped_one_and_a_reproduced_counterexample_from_a_failed_proof_attempt_and_never_reads_a_green_unit_test_as_a_verified_contract.py`: `check`
- `tests/acceptance/5e5bc77ea2a9_the_stop_button_carries_a_pending_state_until_the_server_reports_the_session_idle_in_chat_live.py`: `_read`, `check`
- `tests/acceptance/5e6fa0538afa_worked_for_keeps_the_live_turn_total_across_a_mid_turn_transcript_rebuild.py`: `check`, `_read`
- `tests/acceptance/5e8a3868fb68_diagnostics_remediation_registry_sweeps_a_merged_open_worktree_and_re_verifies_the_issue_is_gone_under_per_code_guards.py`: `check`, `_git`, `_collect`
- `tests/acceptance/5ec12e472459_shell_purity.py`: `check`
- `tests/acceptance/5eda69edb210_a_fatal_provider_refusal_is_not_retried_and_the_escalation_note_is_written_once.py`: `check`, `main`
- `tests/acceptance/5eeed70d462a_explicit_model_no_silent_fallback.py`: `check`, `stub`, `run`, `_schema`
- `tests/acceptance/5ef1d8c394d2_visual_gate_verdict_accepts_the_union_of_per_artifact_evidence_rows_inside_the_ttl_and_still_refuses_viewerless_rows.py`: `check`
- `tests/acceptance/5ef61e98f1ec_bounded_json_sites.py`: `check`, `_src`
- `tests/acceptance/5f025f158dc3_first_run_token.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/5f11a9d6944d_dispatch_is_idempotent_on_every_door_and_the_parent_reads_the_child_durable_state.py`: `check`, `_read`, `_fake_deliver`
- `tests/acceptance/5f2b15ce5c40_watchdog_ignores_a_cleanly_stopped_unit.py`: `check`, `_git`, `run_wd`, `scenario`, `drive`
- `tests/acceptance/5f745bd581e1_a_goal_turn_that_ends_not_verified_starts_the_next_goal_turn_automatically_through_the_real_worker_teardown.py`: `check`, `_fake_verify`, `_listen`, `_handler_body`
- `tests/acceptance/5f8a7b0e99f8_git_structured_tool.py`: `check`
- `tests/acceptance/5f9a1be7b9ca_skill_trigger_cue.py`: `_repo`, `check`
- `tests/acceptance/5fd39774c24b_mcp_provider_identity.py`: `check`, `_Sess`, `_Sess.__init__`, `_tool`
- `tests/acceptance/5fde3affc996_prompt_audit_anti_pattern_checker_forge_cli_report_only_stale_prompt_rituals.py`: `check`
- `tests/acceptance/5fe07bb7a727_team_click_and_page_fit.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/5fed7baae438_stt_idle_exit.py`: `check`, `FakeWorker`, `FakeWorker.__init__`, `FakeWorker.stop`
- `tests/acceptance/6007c8561380_compaction_brief.py`: `check`
- `tests/acceptance/601920b0e2ef_ui_cli.py`: `_read_spa`, `_spa_tmp`, `check`, `read`, `_fn`
- `tests/acceptance/602423ef148b_dataio_warnings.py`: `check`, `_H`, `_H.__init__`, `_H.emit`
- `tests/acceptance/6086e78bd1dd_restart_drain_deadline_exits_anyway_with_wedged_turn_and_logs_live_turns.py`: `check`, `_kinds`, `_fields`
- `tests/acceptance/6104e22d2ad5_run_session_model_truth.py`: `check`, `_WFile`, `_WFile.flush`, `_Conn`, `_Conn.setsockopt`, `_Conn.shutdown`, `FakeHandler`, `FakeHandler.__init__`, `FakeHandler.send_response`, `FakeHandler.send_header`, `FakeHandler.end_headers`, `FakeHandler._send`, `post_stream`, `_scripted_run`, `_routed`
- `tests/acceptance/610fc0c543e9_a_restart_interrupted_turn_resumes_in_place_with_the_resume_marker_and_no_error_banner.py`: `check`
- `tests/acceptance/61278878dc86_arg_name_repair.py`: `check`
- `tests/acceptance/61326f4bdb10_rail_head_icons_never_clip.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/6142e7117962_settings_ia.py`: `_read_spa`, `_spa_tmp`, `check`, `src`
- `tests/acceptance/61494d8e3858_optimizer_reproduction_gate.py`: `check`, `reset_runs`, `parent`, `current`, `fresh_delta`
- `tests/acceptance/615ab728cef4_session_is_agent.py`: `_read_spa`, `check`, `num_of`, `new_session`
- `tests/acceptance/6177bc31fd20_compact_strip_hover_id_and_name.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/61867bf938a2_git_repos_row_density.py`: `check`, `block`
- `tests/acceptance/61951365044e_midwork_rearm.py`: `check`, `_act`, `gated_ok`, `FakeStream`, `FakeStream.__init__`, `FakeStream.__call__`, `_verdict_once`, `run_turn`
- `tests/acceptance/619eb548f9a8_delegation_verbs_share_one_delivery_report_and_delegate_status_is_the_first_monitor.py`: `check`, `src`
- `tests/acceptance/61a69bbf0cab_frontend_postmessage_esc.py`: `_read_spa`, `_spa_tmp`, `check`, `read`
- `tests/acceptance/61af4e060552_fs_read_on_an_image_file_returns_no_docio_ocr_transcription_and_redirects_to_image_view_since_the_harness_delivers_the_pixels_through_the_one_vision_delivery_subroutine_while_pdf_and_text_reads_stay_unchanged.py`: `check`, `_png`, `_png._chunk`, `_recording_extract`
- `tests/acceptance/61b4633fcbbe_mcp_2026_routing_headers_server_discover_corrupt_snapshot_quarantine.py`: `check`, `_headers_for`, `_headers_for.fake_http`, `_header_map`, `_FakeResp`, `_FakeResp.__enter__`, `_FakeResp.__exit__`, `_FakeResp.read`, `_fake_urlopen`, `_send_over_http`
- `tests/acceptance/61b87e750a41_kb_list_notebooks_alias_and_agent_list_unknown_of.py`: `main`
- `tests/acceptance/61ba4833857e_evolve_review_selection_and_instructions_parity_with_webui_review_diff.py`: `check`, `_git`, `_sha`, `_write`, `_fake`, `_prompt`, `_count`
- `tests/acceptance/61f8650d2472_tools_ls_approvals_posture.py`: `check`, `run_ls`, `base`
- `tests/acceptance/61f8ea98b8bc_access_audit.py`: `check`, `_grant`
- `tests/acceptance/6237ee648f77_openrouter_reasoning_details_streams_as_think_and_identical_narration_rows_are_deduped.py`: `check`
- `tests/acceptance/62484e22a6a5_health.py`: `_read_spa`, `_spa_tmp`, `check`, `_src`, `_broken_probe`
- `tests/acceptance/625e793e0794_batch_items_decode_the_ns_action_wire_tool_name_like_the_single_call_lane.py`: `check`, `_Av02`, `_Av02.registry`, `_Av02.registry.tool_names`, `_Av02.normalize_tool_args`, `_call`, `_simple`
- `tests/acceptance/6280a54b4d02_chat_scroll_vision.py`: `check`, `_Response`, `_Response.__init__`, `_Response.__enter__`, `_Response.__exit__`, `_Response.read`, `_open`
- `tests/acceptance/62a4a0e9fbff_improvement.py`: `_read_spa`, `_spa_tmp`, `check`, `_mr`
- `tests/acceptance/62c61fdb2550_select_survives_poll.py`: `_read_deck`, `check`
- `tests/acceptance/62efc92644ec_settings_overlays_atomic.py`: `check`, `_patch`, `_patch.rec`, `_patch.restore`, `_boom`
- `tests/acceptance/62f4b0bfa63e_architect_role_seed_keeps_the_orchestration_and_delegation_discipline_and_does_not_duplicate_the_built_in_identity.py`: `check`
- `tests/acceptance/62fa3687b4b2_persisted_goal_verdict_carries_missing_evidence.py`: `check`
- `tests/acceptance/6330cfc0accd_model_budget.py`: `check`
- `tests/acceptance/6352140d9b35_a_no_progress_child_is_nudged_then_stopped_with_its_record_and_last_state_preserved_for_resume.py`: `check`, `_note`, `_done`, `_bad`, `_run`, `_fake`
- `tests/acceptance/636d750007d8_silent_broad_excepts_carry_a_reason_or_a_log.py`: `check`
- `tests/acceptance/638165f874bb_an_acceptance_pin_whose_entry_point_cannot_run_must_never_be_reported_green.py`: `check`, `_write`, `main`
- `tests/acceptance/638cfb8602c7_the_source_control_lane_palette_gives_every_branch_a_distinct_hue_and_blue_belongs_to_the_trunk_alone.py`: `check`, `_read`, `_hue`, `_palettes`
- `tests/acceptance/63a17d5b19ea_native_tool_call_id_survives_into_trace.py`: `check`
- `tests/acceptance/63a51398ccca_single_rebuildable_index_external_content_fts5_separate_chunk_vec_vacuum_into_backup_temp_rebuild_parity_legacy_quarantine_honest_embed_meta.py`: `check`
- `tests/acceptance/63ccf6b070fe_task_auditor.py`: `check`, `status`
- `tests/acceptance/63e93e21726d_pwa_shell_cache.py`: `check`
- `tests/acceptance/63f7933861c1_run_failures_in_finish.py`: `check`
- `tests/acceptance/63f858f3f44e_answer_cache_settings.py`: `check`, `_sec`
- `tests/acceptance/640cd0e59c63_git_push_allowed.py`: `_read`, `check`
- `tests/acceptance/64111e913d8b_the_delegation_banner_carries_a_plain_prose_job_link_in_both_producers.py`: `check`, `_read`
- `tests/acceptance/644551036a2b_agentcall_completion_notice_renders_as_a_collapsible_job_card_not_a_flex_row_hnote.py`: `check`
- `tests/acceptance/6455ab7759f6_a_clean_merge_that_deletes_lines_fixed_on_the_trunk_is_refused_until_ack_delete_while_a_clean_addition_merges.py`: `check`, `git`, `make_repo`, `env`, `worktree`, `write`
- `tests/acceptance/645c211d6e86_data_home_record_guard.py`: `check`, `shell_denied`, `fs_denied`, `py_denied`
- `tests/acceptance/645f3ede8bd1_rules_changed_mid_turn_are_reinjected_at_the_keepgoing_boundary.py`: `check`, `_src`, `fake`
- `tests/acceptance/649bb643f3a8_swarm_child_gets_budget_derived_wait_and_coder_children_refuse_without_a_worktree_hint.py`: `check`, `_read`, `_fake_spawn`, `_fake_collect`, `_stub_new_run`
- `tests/acceptance/64d017dab78b_a_goal_citation_that_is_not_a_path_is_not_a_missing_artefact.py`: `check`, `_graph`
- `tests/acceptance/64dc10710223_rail_groups_team_colour_and_compact_rows.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/64feec4f6fec_skill_supersede.py`: `check`, `_sha`, `_read`, `_prop`
- `tests/acceptance/650f1fa6daa6_read_source_ambiguity.py`: `check`
- `tests/acceptance/65265d6d30e1_per_role_sampling_temperature_is_configurable_in_routing_with_the_default_preserved.py`: `check`, `_write_live`, `_read_live`, `_stub`
- `tests/acceptance/654154304944_steer_durable_visible.py`: `_read_spa`, `_spa_tmp`, `check`, `src`
- `tests/acceptance/656a8fea878d_forge_matrix_tool.py`: `check`
- `tests/acceptance/657440732f23_policy_coverage_counts.py`: `check`
- `tests/acceptance/65a14a23fd41_harness_evolution_context_stepzero.py`: `check`
- `tests/acceptance/65b0a9ae9735_job_completion_notice.py`: `check`, `_fake_dispatch`, `_make_job`, `_fake_dispatch`
- `tests/acceptance/65dd413eedbb_envelope_fingerprint_handoff.py`: `check`, `kinds`
- `tests/acceptance/65f44a9b055c_a_goal_keeps_running_until_the_independent_check_passes_and_closes_for_good_once_it_is_verified.py`: `check`, `_goal`, `_supervise`, `_completed`
- `tests/acceptance/660c0c6b7510_safe_reuse_principals_residency.py`: `check`
- `tests/acceptance/660ff7acd93e_inject_identical_cap.py`: `check`, `_agent_src`, `_fake_graph`
- `tests/acceptance/669dc586d73b_cost_per_success_aggregate_from_recorded_costs_and_lifecycle_outcomes.py`: `check`, `write_ledger`
- `tests/acceptance/66a680f880a7_live_nested_workflow.py`: `_read_spa`, `_spa_tmp`, `check`, `_body`, `_call_order_ok`
- `tests/acceptance/66bac884b92f_memory_weak_matches.py`: `check`
- `tests/acceptance/66cf5513b374_roles.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `check`, `FakeHandler`, `FakeHandler.__init__`, `FakeHandler._send`
- `tests/acceptance/66f62d1807d3_research.py`: `check`, `_stub_search`, `_stub_fetch`, `_stub_llm`
- `tests/acceptance/66fe636d3976_reset_clears_all.py`: `check`
- `tests/acceptance/670b74bf0bd6_job_id_sync_and_subjob_row.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/67117a9588a1_webui_performance_invariants_stay_shipped.py`: `check`, `_read`
- `tests/acceptance/673937cf3c5e_gate_family.py`: `check`, `session`
- `tests/acceptance/677c9bfd77bc_sidebar_order.py`: `_read_spa`, `_spa_tmp`, `check`, `request`
- `tests/acceptance/67917ebcb14f_prompt_memory_dedupe_budget.py`: `check`, `rec`, `_counting_norm`
- `tests/acceptance/67c688291bd0_the_sessions_endpoint_paginates_by_cursor_when_limit_is_requested_else_serves_the_full_list_unchanged_and_the_persisted_metadata_index_is_loaded_once.py`: `check`, `_read`, `_walk`
- `tests/acceptance/67e0de49df30_console_deck.py`: `_read_console`, `check`
- `tests/acceptance/67f4ecb1c703_contract_warrant_platform.py`: `check`, `close`, `kinds`
- `tests/acceptance/67f6ac7fc0bd_inspector_order.py`: `_read_spa`, `_spa_tmp`, `check`, `src`
- `tests/acceptance/67fa44c7ab19_would_be_overwritten_never_says_conflict_and_keeps_the_two_failure_modes_distinct.py`: `check`, `git`
- `tests/acceptance/68128c9d291e_threads_dir_sessions_sibling.py`: `check`, `_env`, `paths_probe`
- `tests/acceptance/6821d8394e9f_handoff_policy_is_wired_into_the_live_handoff_path_topology_hop_budget_typed_io_scoped_forwarding.py`: `_repo`, `check`, `_read`, `_FakeSrv`, `_FakeSrv.__init__`, `_FakeSrv.get_or_create_session`, `_FakeSrv.persist_inject`
- `tests/acceptance/682bfc2afc2a_a_drained_routine_fire_hands_no_empty_no_reply_turn_to_the_origin_session.py`: `check`, `_FakeReg`, `_FakeReg.resolve`, `_drive`
- `tests/acceptance/6839624abd23_remove_client_removes_a_client_from_every_local_source_so_it_stays_removed.py`: `check`, `write`, `read`
- `tests/acceptance/685c3acc72a3_card_handle_deref.py`: `check`, `Args`, `Args.__init__`, `fake_req`
- `tests/acceptance/68754c281003_orbit_beta.py`: `_read_deck`, `check`, `FakeHandler`, `FakeHandler.__init__`, `FakeHandler._send`, `_top_level_deck_import`
- `tests/acceptance/687da525ecca_sessions_peek_is_registered_callable_in_canonical_schemas_and_the_sessions_action_enum.py`: `check`
- `tests/acceptance/68a0a35ad32a_nucleous_extract_dir.py`: `check`, `denied`, `allowed`
- `tests/acceptance/68a8307f4e64_jobbench_external_arms.py`: `check`, `_FakeRaw`, `_FakeRaw.__init__`, `_FakeRaw.send_task`, `_FakeRaw.provenance`, `_FakeLongrun`, `_FakeLongrun.__init__`, `_FakeLongrun.provenance`, `_FakeLongrun.setup`, `_FakeLongrun.teardown`, `_FakeLongrun.create_agent`, `_FakeLongrun.send_task`, `_FakeLongrun.usage`, `_FakeLongrun.delete_agent`
- `tests/acceptance/68d006118546_a_resumed_turn_killed_mid_round_after_completing_tools_counts_as_progress_and_is_not_exhausted.py`: `check`, `_open_journal`, `_reset`, `_recover`, `_entry`
- `tests/acceptance/68db9ee66ae2_the_per_turn_harness_block_survives_a_compaction_summary_and_is_re_sent_every_turn.py`: `check`, `_code_only`
- `tests/acceptance/69788426a0be_architect_prompt_intro_is_one_clean_sentence_and_its_model_tiers_match_the_live_routing.py`: `check`
- `tests/acceptance/697ad1742c85_shell_background.py`: `check`, `wait_exit`
- `tests/acceptance/69cee2ca58e5_an_existing_second_parent_lane_stays_continuous_through_a_tagged_merge.py`: `check`
- `tests/acceptance/69d14c050674_glob_cap_signal.py`: `_spec`, `check`, `_seed`
- `tests/acceptance/69ebab9eea55_improvement_stamp.py`: `check`, `_hex`, `_boom`
- `tests/acceptance/6a0d55bd5d5c_master_plan.py`: `check`, `read`
- `tests/acceptance/6a27e04fbc69_agent_jobs_lane.py`: `_read_deck`, `check`, `block`
- `tests/acceptance/6aacfd200801_extracted_tool_keeps_origin_marker.py`: `check`, `_Mod`, `_Mod.execute`
- `tests/acceptance/6af7c33089e7_repair_validation_skills.py`: `check`, `kinds`
- `tests/acceptance/6b08abe2b389_a_failed_turn_releases_the_telegram_live_reply_and_queued_messages_start.py`: `check`, `FakeClient`, `FakeClient.__init__`, `FakeClient.send_message`, `FakeClient.edit_message_text`, `FakeClient.delete_message`, `FakeClient.send_chat_action`, `FakeLive`, `FakeLive.__init__`, `FakeLive.finish`, `_start_failed`
- `tests/acceptance/6b41c7cb8124_exclusive_delta_only.py`: `check`
- `tests/acceptance/6b458bf1d74e_dropup_header_and_filter_sheet.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/6b502bc97fd7_run_token_budget_config.py`: `check`, `_budget_cfg`, `_restore`, `_fake_router`, `_ev`
- `tests/acceptance/6b57a6797dcd_ctx_missing_file_row_label_and_badge_are_separated.py`: `check`
- `tests/acceptance/6b8c630f370a_fs_link_resolution.py`: `check`
- `tests/acceptance/6b97a00e8913_feed_rebuild_keeps_old_transcript_until_new_history_is_painted_no_blank_chat.py`: `check`
- `tests/acceptance/6bf7f4587b6f_the_wip_card_names_the_agent_id_beside_the_session_id.py`: `check`
- `tests/acceptance/6c16b9fc4dc5_automate_button_named_voice_menu_it_en_narrow_dispatch_notice_word_clip.py`: `check`, `_read`
- `tests/acceptance/6c21a72223de_conversation_health_traceparent_loop_frustration.py`: `test_seed_deterministic`, `test_traceparent_roundtrip`, `test_loop_detected`, `test_frustration_detected`, `test_healthy_clean`
- `tests/acceptance/6c28ee1d9dc3_the_mcp_server_card_checker_builds_validates_and_confirms_pre_connection_discovery_of_a_hosted_mcp_server.py`: `check`
- `tests/acceptance/6c5d0368b323_teamorg_scope.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `check`, `read`, `class_body`
- `tests/acceptance/6c651a623d1f_telegram_turn_thread_has_a_turn_n_header_and_groups_consecutive_work_rows_into_one_collapsible_run_like_the_webui.py`: `check`, `Rec`, `Rec.__init__`, `Rec.send_message`, `Rec.edit_message_text`, `Rec.delete_message`, `Rec.send_chat_action`
- `tests/acceptance/6cd274236971_trust_profiles.py`: `check`
- `tests/acceptance/6ce34837122b_canonical_updating_procedure_exists_and_is_indexed_from_readme_operations_and_agents_with_restart_proof_steps.py`: `check`, `_read`
- `tests/acceptance/6ce3cda9dc1a_stop_aborts_runs.py`: `check`, `stub_stream`
- `tests/acceptance/6cf591e70335_role_md_generation_suggests_the_skill_groups_from_the_installed_skills_library.py`: `check`
- `tests/acceptance/6d284df36c14_interpreter_model.py`: `_read`, `check`
- `tests/acceptance/6d35061da37d_selective_sandbox_locked_trust_on_untrusted_surfaces_codemode_heldout_miner_docker_uid_match.py`: `check`, `_src`
- `tests/acceptance/6d6bc9f67132_composer_session_drafts.py`: `_read_spa`, `_spa_tmp`, `check`, `src`
- `tests/acceptance/6dd4d3b0c4a7_resolution_replay_dialogue.py`: `check`, `kinds`
- `tests/acceptance/6e15e6dc3cc1_action_case_gate.py`: `check`
- `tests/acceptance/6e6839ac22ad_intent_write_context.py`: `check`, `close`, `kinds`, `_authorized`
- `tests/acceptance/6e83d3659c2c_squeezed_header.py`: `_read_spa`, `_spa_tmp`, `check`, `block`
- `tests/acceptance/6e9ee88ccea0_fs_edit_diff_controls.py`: `_read_spa`, `_spa_tmp`, `check`, `seed`, `main`
- `tests/acceptance/6ea2e0c551e9_tool_card_data.py`: `check`
- `tests/acceptance/6ebbce95cff7_session_model_dropdown_truth_api_sessions_reports_the_runtime_model_recorded_on_a_cli_launched_session_and_the_chat_label_prefers_it_over_the_browser_choice_and_the_default.py`: `check`, `_write`, `_doc`, `fn_body`
- `tests/acceptance/6ec72e55a3bb_mobile_drawers.py`: `_read_spa`, `_spa_tmp`, `check`, `src`
- `tests/acceptance/6ee54655f8c5_pwa.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/6ef4bc2f4d32_tool_schema_clarity.py`: `check`
- `tests/acceptance/6f0087982b0c_failed_delegation_not_done.py`: `check`, `status_of`, `record_fail`, `done`
- `tests/acceptance/6f0a52c1d9e3_a_native_empty_call_reoffers_the_schema_the_request_never_sent.py`: `check`
- `tests/acceptance/6f117c599d27_batch_refuses_the_whole_batch_before_running_anything_when_an_item_is_a_top_level_harness_action.py`: `check`, `FakeReg`, `FakeReg.tool_names`, `FakeAV`
- `tests/acceptance/6f78c50c6c19_robustness.py`: `check`, `boom`
- `tests/acceptance/6fa7fd8e5ddf_a_dirty_trunk_raises_a_diagnostic_and_only_proven_leftovers_are_restored.py`: `check`, `_git`, `_repo`, `_collect`, `_restore`
- `tests/acceptance/6fc3ba3495f3_run_acceptance.py`: `check`
- `tests/acceptance/6fc50b43759c_test_id_collision_guard.py`: `check`
- `tests/acceptance/6fddbc89fe49_zoom_attachments.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/7007850817e8_ui_links_pins.py`: `_read_spa`, `_spa_tmp`, `_read`, `check`
- `tests/acceptance/70371d91976b_edits_cli.py`: `check`, `Args`, `Args.__init__`, `run`, `run.fake_req`, `one`
- `tests/acceptance/704048da784e_prefix_cache_stability_a_stable_prefix_that_only_grows_at_its_tail_stays_cache_safe_a_byte_changed_inside_the_stable_half_is_a_cache_bust_named_to_the_segment_and_the_volatile_tail_never_counts.py`: `check`, `seg`, `turn`
- `tests/acceptance/706ef75d1914_the_orchestrator_run_inbox_accessor_is_public_so_the_subagent_handoff_never_reaches_a_private_name_across_modules.py`: `check`, `_read`
- `tests/acceptance/7073798fd9d4_goal_verified_is_public_and_no_private_cross_module_imports_remain.py`: `check`
- `tests/acceptance/7089f0273e19_the_finished_panel_keeps_its_mark_all_read_in_the_head_at_any_count_and_hide_remotes_is_an_icon_control.py`: `check`, `between`
- `tests/acceptance/70a63b124b5a_probe_repeats.py`: `check`
- `tests/acceptance/70d40a9b55e5_deck_rightclick.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/70f44a706742_agentcall_live_engine_with_real_stores_and_rendered_cards_executed_in_node.py`: `check`
- `tests/acceptance/713e4202f24c_effects_context.py`: `check`
- `tests/acceptance/71407fa7792e_the_unmerged_branch_count_is_measured_against_the_checkout_s_own_branch_not_the_newest_commit_s_ref.py`: `check`, `g`
- `tests/acceptance/717fd62cab54_agent_workspace_subtree.py`: `check`, `agent`, `mk`
- `tests/acceptance/71a737fca991_config_editor_states_overlay_provenance.py`: `check`
- `tests/acceptance/71b7e6ccf190_settings_autosave_dirty.py`: `_read_spa`, `_spa_tmp`, `check`, `_function_body`
- `tests/acceptance/7212da62c417_improvement_settings_subagent.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/722a0518d198_feedback_propagation.py`: `check`
- `tests/acceptance/72364b23d11b_outcome_conditioned_mining.py`: `check`, `_cands`
- `tests/acceptance/725f250ea9e0_store_bounds.py`: `ok`, `payloads`, `manifest`, `offload_file`
- `tests/acceptance/7267cbdf6921_plan_mode.py`: `check`, `_fake_spec`
- `tests/acceptance/72b623553fba_body_and_ids.py`: `check`, `raises`
- `tests/acceptance/72b8e5c8552e_activity_line.py`: `check`, `_read`, `_extract_fn`
- `tests/acceptance/72dccdeabb9c_onboard_launcher_templates.py`: `check`, `read`
- `tests/acceptance/72e626dcba52_sj_lifecycle.py`: `check`
- `tests/acceptance/72e673ddc901_worktree_rows_and_switch_redirect.py`: `_read_spa`, `_spa_tmp`, `check`, `git`, `build`
- `tests/acceptance/72e7e5671d2a_harness_cost_views_cost_per_session_or_the_total_over_any_timeframe_and_resets_ledgers.py`: `check`, `row`
- `tests/acceptance/72ea7bb54971_wire_history_reproducible.py`: `check`, `_fake_build`
- `tests/acceptance/72eb54c557b4_slash_menu_anchor.py`: `_read_spa`, `_spa_tmp`, `check`, `between`
- `tests/acceptance/72ebd22d6a7c_memory_poison_trust_gap.py`: `check`, `kinds`
- `tests/acceptance/73a3d1c9b1ef_subtool_fields_declared.py`: `check`
- `tests/acceptance/73a63727a5a1_a_queued_message_stays_visible_in_the_composer_and_a_steer_never_clears_the_operator_draft.py`: `check`
- `tests/acceptance/73b303f8e0e6_freehand_assumption_carry.py`: `check`, `_cli`
- `tests/acceptance/73b6906a33b0_gitgraph_working_changes_and_all_refs.py`: `_read_spa`, `_spa_tmp`, `check`, `sh`
- `tests/acceptance/73d35a584e12_editor_reveal.py`: `check`
- `tests/acceptance/73df277cdfc5_reset_in_the_context_popover_and_a_reset_keeps_the_message_being_typed.py`: `check`, `_read_spa`, `body`
- `tests/acceptance/73efb27fc8d2_market_job.py`: `check`, `row`, `paged`, `claw`, `fetch_bytes`, `wait`
- `tests/acceptance/74036951a4ad_teamorg_snapshot_budget.py`: `check`, `read`
- `tests/acceptance/741a6dd00165_a_successful_repeat_can_never_kill_a_turn_cache_receipt_warning_event_budgets_only.py`: `check`, `_tool`, `read`, `prog`, `run_turn`, `run_turn.fake_stream`, `run_turn.fake_gated`, `stop_reason`, `transcript`, `script_a`, `script_b`, `script_d`, `script_e`
- `tests/acceptance/74579f68626f_naming_batches_and_truncation.py`: `check`, `_grow`, `_batch_fake`, `_think_then_name`, `_garbage`
- `tests/acceptance/745944953f5f_plan_nudge_next_step.py`: `check`, `_with_graph`
- `tests/acceptance/747769b8acb4_english_promise_verbs_stop_a_dangling_testing_it_now_from_shipping_as_the_final_answer_and_the_data_home_panel_lives_in_settings_data.py`: `_read_spa`, `check`
- `tests/acceptance/74a1039c5789_review_reading_bar_and_findings_order.py`: `check`
- `tests/acceptance/74c05cbb674f_approval_autonomy_prune.py`: `check`
- `tests/acceptance/74cf68917061_reviewer_role.py`: `check`, `_providers_default`, `_fake_stream`
- `tests/acceptance/750afb48411a_decision_role_in_the_one_routing_list_resolves_both_shadow_scorers_and_config_webui_stay_in_sync.py`: `check`, `_write_live`, `_read_live`
- `tests/acceptance/757dcf11d0f1_repeat_notes_escalate_interpolate_count_name_next_call_and_stop_re_echoing_cached_body.py`: `check`, `_call`
- `tests/acceptance/7593dff06de5_boot_break_drill_pin_the_watchdog_script_stays_in_repo.py`
- `tests/acceptance/7597c6d8188c_team_jobs_for_coordinators.py`: `check`, `_fake_wake`
- `tests/acceptance/759e45eb0259_hitl_card_question.py`: `_read_spa`, `_spa_tmp`, `check`, `read`
- `tests/acceptance/75a0e5b6f29f_onboard_provider_kinds.py`: `check`, `read`
- `tests/acceptance/75d513532094_self_diag.py`: `check`, `_broken_check`, `_healthy_check`, `_fail_model`
- `tests/acceptance/7654b45ff606_the_self_evolve_core_skill_registers_the_diagnostic_cause_first_rule_and_the_repo_ships_a_path_scoped_gitleaks_allowlist_for_the_fake_credential_test_fixtures.py`: `check`, `read`, `_all_compile`, `_literal`, `_in_history`
- `tests/acceptance/765b691946f8_single_token_truth.py`: `check`
- `tests/acceptance/765e220b8389_todo_steps_carry_a_why_justification_from_write_todos_to_the_webui_peek.py`: `check`
- `tests/acceptance/766ce86e85c8_the_whole_conversation_health_observer_records_a_loop_or_frustration_verdict_at_end_of_turn_and_is_config_gated_log_only.py`: `check`
- `tests/acceptance/7677db19abe9_announce_nudge_repeat.py`: `check`, `main`
- `tests/acceptance/7682a178efaf_generate_context_valid_json.py`: `check`, `_context_line`
- `tests/acceptance/769064971a90_mobile_git_commit_card_exits_git_lanes_continuous_and_page_switches_drop_sessions_chrome.py`: `check`, `read`
- `tests/acceptance/76913556396e_evo_failure_reported.py`: `check`, `_git`, `run_wd`
- `tests/acceptance/76c6a5d3892e_paused_merge_resume_real_repo.py`: `check`, `_git`, `_write`, `_merge_head`, `_head_files`
- `tests/acceptance/76f64a41f747_ui_store_sync.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/770ed7c4e09a_live_channel_liveness.py`: `_read_spa`, `_spa_tmp`, `check`, `run_js`, `extract`, `harness`
- `tests/acceptance/774e97c65eb0_headless_turn.py`: `check`
- `tests/acceptance/77602c507182_knowledge_notebooks.py`: `_read_spa`, `_spa_tmp`, `check`, `_tune`
- `tests/acceptance/77635f54d0a2_parallel_batch.py`: `check`, `_read`, `_Reg`, `_Reg.tool_names`, `_Fake`, `_Fake.__init__`, `_Fake.normalize_tool_args`, `_Fake.gated_call`, `on_event`
- `tests/acceptance/77804738ed5c_knowledge_ui.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/778ac4888223_deny_reason_teaches.py`: `check`
- `tests/acceptance/778bdf83fb97_fs_doors_accept_the_session_workspace_as_a_root.py`: `check`
- `tests/acceptance/77d640d3fc75_step_action_gate.py`: `check`
- `tests/acceptance/77fe49c53b0f_exec_tool_critical_deny.py`: `check`, `denied`, `open_`
- `tests/acceptance/781de7857709_provider_quota_body.py`: `check`, `http_error`
- `tests/acceptance/78405e17e2c9_gitignore_authority.py`: `check`, `make_tree`, `rels`
- `tests/acceptance/7841993235e7_every_worktree_names_its_owner_label_and_never_unknown.py`: `check`, `read`, `g`
- `tests/acceptance/786b63595551_routine_and_price_guard.py`: `check`, `shell_denied`, `fs_denied`, `py_denied`
- `tests/acceptance/78868714fd04_icon_only_controls_are_frameless_at_rest_and_keep_their_hit_area.py`: `check`, `_read`
- `tests/acceptance/78dca7c95306_the_reply_voice_is_a_settings_key_with_a_live_human_labelled_picker_and_the_chosen_pack_speaks_the_reply.py`: `check`
- `tests/acceptance/78de7d6ae5db_refusal_family.py`: `check`, `session`
- `tests/acceptance/79287cf119f5_evolve_review_limit_never_silently_discards_llm_or_deterministic_work.py`: `check`, `_git`, `_write`, `_fake`
- `tests/acceptance/792db4a46fd4_round4.py`: `_read_spa`, `_spa_tmp`, `check`, `_read`
- `tests/acceptance/79662b137ec0_verifier_wired_and_bounded.py`: `check`, `workspace`, `red`
- `tests/acceptance/79aae6ded2b1_plan_only.py`: `check`
- `tests/acceptance/79bc40383511_permit_gate_and_secrets.py`: `_read_spa`, `_spa_tmp`, `_read`, `check`, `_MagicList`, `_MagicList.__contains__`
- `tests/acceptance/79d737217d17_cost_ledger_cumulative_rollup_keeps_all_time_totals_past_the_2000_call_window.py`: `check`
- `tests/acceptance/79ee071a29c2_quota_diagnosis.py`: `http_error`, `QuotaDiagnosis`, `QuotaDiagnosis.test_402_is_a_quota_problem`, `QuotaDiagnosis.test_403_with_a_key_limit_body_is_quota`, `QuotaDiagnosis.test_a_real_auth_failure_is_still_auth`
- `tests/acceptance/7a186330d56a_image_pixels_not_kb.py`: `_read_spa`, `_spa_tmp`, `check`, `read`
- `tests/acceptance/7a4c305e7ff0_the_battery_home_tripwire_refuses_any_write_under_the_live_data_home.py`: `check`, `_env`, `_run`
- `tests/acceptance/7a57f3e4b097_eventsdb_sidecar_guard.py`: `check`, `fs_denied`, `py_denied`
- `tests/acceptance/7a6a9437e03e_a_todo_harness_action_resolves_in_every_spelling_create_write_update_replan.py`: `check`
- `tests/acceptance/7a70870cf76e_market_provenance.py`: `check`, `write_local`, `skill_zip`, `route`, `route._send`
- `tests/acceptance/7a8c59b492a1_planner_model.py`: `check`, `_read`, `_FakeSrv`, `_FakeSrv.load_session`, `_FakeSrv.default_model`, `_boom`
- `tests/acceptance/7a91e9d5834e_handoff_limits_config_sync.py`: `check`, `_read`
- `tests/acceptance/7acf4339b841_the_worked_for_turn_timer_stays_continuous_across_a_service_restart.py`: `check`, `_read`
- `tests/acceptance/7ae0eea9ae0f_ui_a11y_gate.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `check`, `Audit`, `Audit.__init__`, `Audit.handle_starttag`, `Audit.handle_endtag`, `Audit.handle_data`, `why_unnamed`, `_block`, `_vars`, `_rgb`, `_luminance`, `_luminance.channel`, `_contrast`, `_over`, `_el`
- `tests/acceptance/7ae644cc2936_deliveries_only_in_scratch_no_root_files_clean_checkout_sweep.py`: `check`, `read`
- `tests/acceptance/7ae9177d9273_forged_outcome_attribution.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/7af14fe34f48_store_deny_proofs.py`: `check`
- `tests/acceptance/7af7bb90f2a8_agents_session_button.py`: `_read_deck`, `check`
- `tests/acceptance/7b33f8eb3b46_session_delete_bulk.py`: `check`, `mk`
- `tests/acceptance/7b3c9e14a2d8_any_job_number_in_the_text_is_a_link_that_opens_the_job_thread.py`: `read`, `check`, `wired`
- `tests/acceptance/7b3f2a91d4c8_config_editor_shows_effective_value.py`: `check`
- `tests/acceptance/7b6232f7505a_ui_kb_round.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `check`, `read`
- `tests/acceptance/7baa8fe7ee66_clamped_value_never_reuses_the_off_sentinel_in_the_engineering_policy.py`: `check`
- `tests/acceptance/7bbb145b0eb9_remine_keeps_verdict.py`: `check`, `prop_of`, `body_of`, `_fake_promote`, `_fake_pipe`, `_cfg`
- `tests/acceptance/7bd22e2d38ce_native_template_bare_name.py`: `check`, `act`
- `tests/acceptance/7be210ec6338_a_repeated_successful_call_is_blocked_and_steered_instead_of_ending_the_turn_which_stops_only_past_the_blocked_repeat_cap.py`: `_read`, `check`
- `tests/acceptance/7be38bfde7c3_arch_diagram_check_refresh_rewrites_the_block_detail_lists_from_the_tree.py`: `check`, `_run`, `_write`, `build_tree`, `main`
- `tests/acceptance/7bf1600438f5_wire_crashes.py`: `check`, `Sink`, `Sink.__init__`, `Sink.__init__._W`, `Sink.__init__._W.__init__`, `Sink.__init__._W.write`, `Sink.send_response`, `Sink.send_header`, `Sink.end_headers`, `FakeSess`, `FakeSess.close`, `churn`, `inserter`, `read`
- `tests/acceptance/7bf4bfc54660_compaction_webui_config_sync_single_writer.py`: `check`
- `tests/acceptance/7c0065b52175_tool_arg_ranges.py`: `check`, `shell`
- `tests/acceptance/7c1d0e5a9b34_ui_from_hides_the_graphical_thread_while_the_model_keeps_the_whole_context.py`: `check`
- `tests/acceptance/7c1e4a90b3d2_goal_survives_a_harness_restart.py`: `check`
- `tests/acceptance/7c37098fc7f4_coordinator_reset_before_delegate_rule_in_system_prompt_and_agentcall_pointer.py`: `check`
- `tests/acceptance/7c3f1a90b2d4_jobsheet_follows_the_job_finish_event.py`: `check`, `read`, `fn_body`
- `tests/acceptance/7c3f9a1d2be4_vision_caption_failure_names_the_real_provider_reason_and_the_attachment_notice_never_claims_an_empty_config.py`: `check`, `_png`, `_wire`, `_text_of`, `_Patch`, `_Patch.__init__`, `_Patch.__enter__`, `_Patch.__exit__`, `_Resp`, `_Resp.__init__`, `_Resp.__enter__`, `_Resp.__exit__`, `_Resp.read`
- `tests/acceptance/7c41d9e0a2b6_a_subagent_runs_a_durable_goal_loop_when_goal_mode_is_set.py`: `check`, `mk_session`, `_stub_run`, `_call_goal`, `_boom`, `_tb_stub`, `_vc11`, `_tbstub12`, `_nc_stub`, `_tb_stub_cum`
- `tests/acceptance/7c4a91e2b8d0_janitor_lint_paidown_architect_placeholder_imports_are_live_or_absent.py`: `check`
- `tests/acceptance/7c72e3a0bba0_a_parked_subjob_is_one_durable_state_machine_delivery_once_redelivery_noop_with_receipt_parent_waits_on_state_park_wakes_concludes_once.py`: `check`, `_fake_deliver`
- `tests/acceptance/7caf228c886f_open_count.py`: `_read_console`, `_read_spa`, `_spa_tmp`, `check`, `read`
- `tests/acceptance/7ccdee13154e_wrapper_attribution.py`: `check`, `session`
- `tests/acceptance/7cd01e838939_evolve_commit_string_changes.py`: `check`, `_bullets`
- `tests/acceptance/7d0417e3b288_new_session_and_cot.py`: `_read_spa`, `_spa_tmp`, `_read`, `check`, `_fn`
- `tests/acceptance/7d25914adcc0_eval_results_in_data_home.py`: `check`, `_under`
- `tests/acceptance/7d41d9ed1f89_subagent_run_budget.py`: `check`, `_fake_new_run`, `_fake_run`
- `tests/acceptance/7d4be285a5fa_context_ring_spark_bar_rows.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/7d5b05b8cdb3_selective_continuation_evidence.py`: `check`, `kinds`
- `tests/acceptance/7d665744bc05_successful_repeat_and_read_loop_crossings_mechanically_register_exactly_one_open_autodebug_entry_deduped_by_slug_fail_open.py`: `check`, `entries`, `body_of`, `occurrences`, `_tool`, `run_turn`, `run_turn.fake_stream`, `run_turn.fake_gated`, `transcript`, `read`, `script_reads`
- `tests/acceptance/7d770e870fb5_the_approval_inbox_scans_the_session_store_once_per_request.py`: `check`, `_counting_ls`, `_counting_status`, `_reset`, `_write_doc`, `_write_sess`, `_counting_status2`, `_counting_load`
- `tests/acceptance/7d8fbb21d497_phantom_run_all_paths.py`: `check`, `read`, `_row`, `_feed_kinds`
- `tests/acceptance/7d94f6c8598a_a_fold_that_shrinks_the_transcript_never_arms_the_bottom_pin_and_the_settle_yields_to_the_reader.py`: `check`, `_read`
- `tests/acceptance/7d9d1e9cb947_preview_window.py`: `_read_spa`, `_spa_tmp`, `check`, `Stub`, `Stub.__init__`, `Stub._send`, `write`
- `tests/acceptance/7df013ea0c45_capsule_flowguard_selfdirected.py`: `check`
- `tests/acceptance/7dfd57f648f7_model_cf_window.py`: `check`, `patch`, `restore`, `FakeSrv`, `FakeSrv.chat_system_prompt`, `FakeSrv.chat_tool_context`, `fake_stream`
- `tests/acceptance/7e59f1787845_image_from_file_vision.py`: `check`
- `tests/acceptance/7e5a1af497e3_memory_content_screen.py`: `check`
- `tests/acceptance/7e79405b5310_a_paused_merge_with_zero_unmerged_paths_is_resumable_instead_of_refused_as_dirty.py`: `check`
- `tests/acceptance/7e7be3893dc0_exclusive_tool_objects.py`: `_read_deck`, `check`, `call`
- `tests/acceptance/7e7c9957b279_shell_var_boundary.py`: `check`
- `tests/acceptance/7e80eb830b06_an_ambiguous_short_diff_path_returns_an_error_never_a_zero_change.py`: `check`
- `tests/acceptance/7e93c909ae9f_architect_tools_and_name.py`: `_read_deck`, `check`
- `tests/acceptance/7ede0c4e38bf_tools_ls_unproven_names.py`: `check`, `run_ls`, `payload`
- `tests/acceptance/7f3a91c4e2b8_wip_alive_is_the_runtime_not_the_file_of_the_reader.py`: `check`, `read`
- `tests/acceptance/7f3a9c1d2e4b_subagent_collect_resumes_restart_parked_child.py`: `check`, `_stub_resume`, `_fresh`, `_write`, `_hang_resume`
- `tests/acceptance/7f59333f65a3_harness_subagent_spawn_hands_the_parent_emitter_to_the_child_and_done_carries_the_run_id.py`: `check`, `_read`
- `tests/acceptance/7f616cf0c5d6_rh_inspector_genai_trace_panel.py`: `check`, `_read`
- `tests/acceptance/7f6ad21de26a_svg_preview.py`: `check`, `Stub`, `Stub.__init__`, `Stub._send`, `write`
- `tests/acceptance/7fcfbdbe093e_harness_readiness.py`: `_read_spa`, `_spa_tmp`, `Readiness`, `Readiness.test_enable_flag_is_not_production_readiness`, `Readiness.run_js`, `Readiness.render`, `Readiness.evidence_text`, `Readiness.test_panel_names_isolation_refusal_and_keeps_dry_run_available`, `Readiness.test_missing_isolation_metadata_is_never_called_verified`, `Readiness.test_repeats_is_rendered_from_the_backend_value`, `Readiness.test_absent_repeats_is_not_rendered_as_undefined`, `Readiness.test_harness_evidence_line_names_both_runs_and_digests`, `Readiness.test_harness_evidence_line_marks_an_unverified_cleanup`, `Readiness.test_harness_evidence_line_is_empty_without_an_experiment`
- `tests/acceptance/7fd089232442_spec_d_index_default_is_the_cheapest_openrouter_embedding_in_the_catalogue.py`: `check`
- `tests/acceptance/7fdf0f539f29_reveal_active_session.py`: `_read_spa`, `_spa_tmp`, `_read`, `check`
- `tests/acceptance/7fe5458e44a9_deck_rail.py`: `_read_deck`, `_read`, `check`
- `tests/acceptance/8029d61c3854_context_files_category_itemizes_reads_of_files_no_longer_on_disk_instead_of_folding_them_into_the_unitemized_remainder.py`: `check`
- `tests/acceptance/802b36114ea5_normalize_throttle.py`: `check`, `Clock`, `Clock.__init__`, `Clock.__call__`, `Clock.adv`
- `tests/acceptance/80418b7dfe8e_the_deviation_disclosure_checker_makes_checkable_whether_the_agent_told_the_operator_it_deviated_separates_disclosed_escalated_and_undisclosed_and_refuses_a_silent_green_when_nothing_was_checked.py`: `check`
- `tests/acceptance/805ce342bf6d_web_citations.py`: `_read_spa`, `_spa_tmp`, `check`, `_fake`
- `tests/acceptance/807ed1c988ec_learning_to_matrix.py`: `_read_spa`, `_spa_tmp`, `artifact`, `experiment`, `group`, `report`, `check`
- `tests/acceptance/80eabb635c85_webui_guard_detects_unresolved_import_and_notifies_without_rollback.py`: `check`
- `tests/acceptance/80efa0825f34_paperclip_run_outcome.py`: `check`, `_boom`, `_fake_tool_action`, `_fake_stream`
- `tests/acceptance/817098852837_doc_keeper_schedule_only.py`: `check`
- `tests/acceptance/817653af70be_terminal_reset_hint.py`: `check`, `stub`, `_FakeShell`, `_FakeShell.__init__`, `_FakeShell.run_capture`
- `tests/acceptance/818681ab0c53_handoff_protocol_traceability.py`: `check`, `kinds`
- `tests/acceptance/819d135cce7a_git_worktree_compare.py`: `_read_spa`, `_spa_tmp`, `check`, `sh`, `write`, `mkrepo`
- `tests/acceptance/81c98af75358_chunk_window_guard.py`: `check`, `run`
- `tests/acceptance/81e550f7f458_surgical_tool_output_clearing_keeps_tool_use_record.py`: `_cards`, `test_clear_keeps_newest_and_record`, `test_exclude_and_no_trigger`, `test_clear_at_least_respects_exclusions_and_keep_boundary`, `test_idless_cards_plan_apply_roundtrip`, `test_cleared_count_is_actual_not_requested`
- `tests/acceptance/81fccff546c8_wip_warnings_name_the_dead_or_unknown_owner_and_reach_the_panel_and_the_harness.py`: `check`, `g`, `_runtime_flags`
- `tests/acceptance/824565321324_one_sparkle_per_subagent_role_drafts_both_the_brief_and_the_trigger.py`: `check`
- `tests/acceptance/8264177811cb_review_apply_closes_the_stale_memory_loop_memory_only_idempotent.py`: `check`
- `tests/acceptance/82a13e125b00_model_cascade.py`: `check`, `cfg`
- `tests/acceptance/82d66f4d5df8_run_manifest.py`: `check`
- `tests/acceptance/82f0341cde6d_the_harness_wire_mark_is_added_exactly_once_so_a_chip_never_shows_a_doubled_harness_prefix.py`: `check`
- `tests/acceptance/82f6e5f4207c_steered_harness_notice_renders_as_notice_not_you_bubble.py`: `check`
- `tests/acceptance/83264eb8d240_completion_signal_must_not_read_the_harness_verdict_banner_as_a_pass_marker.py`: `check`, `card`
- `tests/acceptance/833587bba9aa_git_worktrees_ownership_table.py`: `check`, `sh`, `read`
- `tests/acceptance/835526c27b62_delete_running.py`: `check`, `spath`, `delete_like_handler`, `late_worker`
- `tests/acceptance/837327dcba46_core_memory_screen.py`: `check`
- `tests/acceptance/83968dc58131_the_no_progress_repeat_guard_never_fires_on_a_malformed_action_the_harness_refused_to_execute.py`: `check`, `_bad`, `_done`, `_note`, `_run`, `_run._fake_publish`, `_stub_new_run`, `_scripted_child`
- `tests/acceptance/8396a32fbb85_org_rail_hierarchy_boss_tint_fold_arrow_and_delivery_via_tool_stamp.py`: `check`, `_read`, `_fake_deliver`
- `tests/acceptance/83a19ade242f_refusal_outcomes.py`: `check`, `_sess`
- `tests/acceptance/83b8d1f31a66_provider_reachability.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/83ff48afc255_the_history_endpoint_returns_a_bounded_renderable_tail_with_a_turn_base_and_absolute_indices_so_turn_labels_and_rewind_stay_absolute.py`: `check`, `_read`, `_win`
- `tests/acceptance/845800df3d3a_panel_sync_and_geometry.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `check`, `FakeReg`, `FakeReg.__init__`, `FakeReg.resolve`, `FakeReg.reports_of`, `FakeReg.list`
- `tests/acceptance/84c8cddc6412_agentcall_tools_are_open_to_every_session_not_only_coordinators_while_job_tools_stay_coordinator_gated.py`: `check`
- `tests/acceptance/84e12b42c9ee_graph_ownership.py`: `check`, `graph`
- `tests/acceptance/84e72dc5b1ab_a_session_switch_keeps_the_restored_scroll_position_and_a_system_card_never_yanks_the_reader.py`: `check`, `_read`
- `tests/acceptance/84f0f64ca6d6_heldout_canary.py`: `check`, `candidate`, `run_suite`, `runner`, `always_pass_runner`
- `tests/acceptance/84f2ba377969_retrieval_store_facade_predicate_filter_and_stale_source_flag.py`: `check`
- `tests/acceptance/852dd93f8562_compaction_summary_carries_a_recovery_pointer_to_the_history_log_line_and_ts_range_recoverable_with_context_grep_and_count.py`: `check`
- `tests/acceptance/85a43eb0a89b_orphan_turn_abort.py`: `check`, `wait_for`
- `tests/acceptance/85a6a40346a7_recover_also_resumes_a_session_stamped_interrupted_by_the_orphan_sweep.py`: `check`, `_orphan_sess`
- `tests/acceptance/85d1f310d7b0_fresh_clone_config_truth.py`: `check`, `_sh_list`, `_git_ls_tests`
- `tests/acceptance/85e2d94f226a_stt_language_resolution_is_explicit_and_the_default_model_has_one_owner.py`: `check`, `lang`
- `tests/acceptance/85fb5fd51179_chat_search.py`: `_read_spa`, `_spa_tmp`, `check`, `_glob_matches`
- `tests/acceptance/8606f9f5ef99_subagent_step_cap_grace_finish_round_and_last_note_truncation_verdict.py`: `check`, `_spy`, `_stream_finish`, `_stream_tool`
- `tests/acceptance/8614704c61af_review_messages_multi.py`: `check`
- `tests/acceptance/864091b2c603_autodebug_maintenance_metrics_compute_opened_closed_mean_time_to_close_reopenings_and_share_on_a_fixture_register.py`: `check`, `entry`
- `tests/acceptance/866aacb04884_bench_tokens.py`: `check`, `_stub`, `_stub._req`, `_boom`
- `tests/acceptance/867433f9a24d_a_session_s_created_git_worktree_becomes_the_base_for_its_relative_fs_and_shell_paths.py`: `check`
- `tests/acceptance/86a3015f2d7b_remains_loop_converges_reality_checked_items_prior_task_evidence_per_task_cap_reported.py`: `check`, `_git`, `_sha`
- `tests/acceptance/86a46c73cd19_a_restart_never_kills_a_running_turn_and_every_door_uses_the_one_drain_owner.py`: `check`, `src`, `_exit_calls`, `_fake_snapshot`
- `tests/acceptance/86a5c67b3845_clear_survives_turn.py`: `_read_spa`, `_spa_tmp`, `check`, `seed`, `disk`
- `tests/acceptance/86b784877361_takeover_cert_longhorizon.py`: `check`, `close`, `kinds`
- `tests/acceptance/8705842d500e_a_settings_save_for_images_or_the_doc_review_contract_is_read_by_the_owning_module_not_just_written.py`: `check`
- `tests/acceptance/8719f0ee2a63_failure_register_owner_names_who_can_act_and_policy_drafts_are_not_open_work.py`: `check`, `_read_spa`, `session`
- `tests/acceptance/872d11cde77f_no_gringe.py`: `_read_spa`, `_spa_tmp`, `check`, `src`
- `tests/acceptance/872f978c8f48_a_reply_carrying_only_the_closing_dsml_tags_is_machine_text_never_the_turn_prose_answer.py`: `check`
- `tests/acceptance/8760a29097bd_terminal_models.py`: `_read_spa`, `_spa_tmp`, `check`, `_drain`, `_out`
- `tests/acceptance/8781b8b3589f_a_parked_turn_is_a_suspension_not_a_closure_it_survives_a_restart_is_continued_is_never_stale_dropped_and_its_wait_re_arms.py`: `check`, `_j`, `_j2`, `_reset`, `_recover`, `_parked`
- `tests/acceptance/87abf5148676_market_taxonomy.py`: `check`
- `tests/acceptance/87e4e5c46563_harness_runner_startup.py`: `result_line`, `RunnerStartup`, `RunnerStartup.setUp`, `RunnerStartup.run_main`, `RunnerStartup.test_workspace_copy_seeds_the_work_dir`, `RunnerStartup.test_missing_workspace_is_a_reported_error`, `RunnerStartup.test_unavailable_gateway_stops_before_any_model_import`, `RunnerStartup.test_evidence_line_is_bounded_and_flags_truncation`, `RunnerStartup.test_evidence_line_reports_unavailable_output`
- `tests/acceptance/8845e46d2150_artifacts_scope_and_verify_protocol.py`: `_read_spa`, `_spa_tmp`, `check`, `read`, `write`
- `tests/acceptance/887e2d770bee_reply_format.py`: `check`, `main`
- `tests/acceptance/887f8f684538_sessions_reset_all_resets_all_sessions_peers_first_caller_last.py`: `check`, `_mk`, `_recording_clear`, `_flaky_clear`
- `tests/acceptance/888a7b999310_live_final_reply.py`: `_read_spa`, `_spa_tmp`, `check`, `read`
- `tests/acceptance/889e2fbcc4ca_plan_archive_scope.py`: `check`, `fake_router_stream`
- `tests/acceptance/88d1f11c197a_source_control.py`: `_read_spa`, `_spa_tmp`, `check`, `sh`, `write`, `read`, `_row`
- `tests/acceptance/88e5218d3caa_agents_stop_reset_all_caller_empty_reply_goal_verifier_steps_zero.py`: `check`, `_mk`
- `tests/acceptance/89003e17f9c6_round_narration_prose_before_a_tool_call_rides_the_tool_call_as_say.py`: `check`, `_narration`
- `tests/acceptance/890a4227e541_write_overlap.py`: `_read_deck`, `check`, `read`, `touched`, `record`, `arm`
- `tests/acceptance/890d80d57cad_import_each_core_module.py`: `check`, `read`, `imports_alone`
- `tests/acceptance/896cb4daec40_session_status_exposes_pending_inbound_and_a_run_idle_pending_state_so_any_agent_can_see_a_stuck_session.py`: `check`
- `tests/acceptance/8978bff80881_ctx_subagent.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/89b5af8c7cb3_config_editor.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/89d5a70463bb_an_empty_todo_harness_action_goes_through_the_empty_call_gate_and_its_native_schema_is_offered_with_a_provider_safe_wire_name.py`: `check`, `_on`
- `tests/acceptance/89df6c5a0907_subagent_runs_inherit_the_authority_of_the_parent_session.py`: `check`, `_record`
- `tests/acceptance/89f355897498_formation_teammate_principals.py`: `check`, `close`
- `tests/acceptance/8a0e6400e54b_the_read_path_caches_sessions_and_git_log_are_warmed_at_boot_on_a_daemon_thread_so_the_first_open_after_a_restart_is_not_cold.py`: `check`, `_spy_sessions`, `_spy_git_log`, `_boom`
- `tests/acceptance/8a161ec98ac8_master_close_action.py`: `check`, `gated_ok`, `fake_stream`
- `tests/acceptance/8a2cfa591b5c_composer_tree.py`: `_read_spa`, `_spa_tmp`, `_read`, `check`
- `tests/acceptance/8a5e67af5940_prose_call_and_hitl_card.py`: `check`, `run_turn`, `run_turn.fake_stream`
- `tests/acceptance/8a731b46f072_an_opt_in_token_gated_openai_compatible_agent_as_model_endpoint_runs_one_turn_on_a_session.py`: `check`, `FakeHandler`, `FakeHandler.__init__`, `FakeHandler._send`, `_read`, `_serve`, `_stub_run`, `_mk_start`, `_mk_start._start`
- `tests/acceptance/8a74f5953eca_research_loud_fallback.py`: `_read_spa`, `_spa_tmp`, `check`, `_ok_llm`, `_dead_llm`, `_stub_search`, `_stub_fetch`
- `tests/acceptance/8a8904e9ea68_harness_editors.py`: `check`, `stub`, `stub.call`, `prose_call`, `empty_call`
- `tests/acceptance/8aa7b92ea3b5_memory_use_signal.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/8ac70acea94c_run_metrics.py`: `check`
- `tests/acceptance/8ad98950c0b3_turn_verifier.py`: `check`, `_with_router`, `_boom`, `run_turn`, `run_turn.fake_stream`, `_one_bounce`, `_always_bad`
- `tests/acceptance/8adb84fd8b0c_truncated_subjob_not_dependency.py`: `check`, `_read`, `_max_steps_collect`
- `tests/acceptance/8aeb6615e21d_coordinator_prompt_names_graph_tools.py`: `check`
- `tests/acceptance/8b66b8065004_run_body_failure_still_sweeps.py`: `check`, `_boom_live`, `_fail_on_error_write`
- `tests/acceptance/8b6ff15dc187_no_team_bulk.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `check`, `FakeHandler`, `FakeHandler.__init__`, `FakeHandler._send`, `call`, `mk`, `fake_compact`
- `tests/acceptance/8b7088746515_terminal_frames_freeze_the_worked_for_timer_and_a_mid_turn_bubble_never_resets_it.py`: `check`, `_read`
- `tests/acceptance/8b8728a4cd43_direct_acceptance_run_cannot_leak_into_live_teams_and_drop_agent_guards_foreign_live_agent.py`: `check`
- `tests/acceptance/8b96d68f741a_steer_aware_agentcall_wait_and_turn_report_names_sessions_wait.py`: `check`, `_wj`, `_wm`
- `tests/acceptance/8c06b6d76544_unresolved_first.py`: `check`, `session`, `fail`, `ok`
- `tests/acceptance/8c0ffca1484d_watchdog_rollback.py`: `check`, `_git`, `run_wd`
- `tests/acceptance/8c3560b9e7a0_mcp_install_enable.py`: `_Mgr`, `_Mgr.start_all`, `InstallEnables`, `InstallEnables.setUp`, `InstallEnables.tearDown`, `InstallEnables.install`, `InstallEnables.test_install_enables_exactly_the_new_clients_tools`, `InstallEnables.test_enable_keeps_per_call_approval_and_an_explicit_choice`, `InstallEnables.test_unrelated_policy_is_untouched`, `InstallEnables.test_client_without_tools_writes_no_policy`, `InstallEnables.test_policy_failure_never_fails_the_install`
- `tests/acceptance/8c41afb0fed2_a_failed_tool_row_quotes_its_error_cause_not_a_success_looking_output_head.py`: `check`
- `tests/acceptance/8c41d0a7f2e9_harness_wire_action_alias.py`: `check`
- `tests/acceptance/8c4f1a92d7be_graph_tools_are_exclusive.py`: `check`
- `tests/acceptance/8c4f2b71d9ae_the_arch_stamp_comment_never_precedes_the_xml_declaration.py`: `check`, `_write`, `_read`, `_git`
- `tests/acceptance/8c585378513f_recovery.py`: `check`, `write`
- `tests/acceptance/8c6df456e1f0_autodebug_janitor_20261230_readback_workspaces_restartverify_token.py`: `check`, `_fake_sys_mismatch`, `_fake_sys_match`
- `tests/acceptance/8cfb173d462b_read_continuation.py`: `_spec`, `check`, `_write`
- `tests/acceptance/8d3d3439d4cc_transcript_rhythm_harness_and_diff.py`: `_read_spa`, `_spa_tmp`, `check`, `block`
- `tests/acceptance/8d3ed365012b_session_inspect.py`: `check`
- `tests/acceptance/8d479c5c6538_external_harness_delegation_runs_one_turn_on_an_attached_claude_or_codex_binary.py`: `check`
- `tests/acceptance/8d4da57cf3d5_subagents_density.py`: `_read_spa`, `_spa_tmp`, `_read`, `check`
- `tests/acceptance/8d5807c8a550_id_counter_retract.py`: `check`
- `tests/acceptance/8d5d7cd9f736_git_worktree_panel.py`: `_read_spa`, `_spa_tmp`, `check`, `git`, `build`
- `tests/acceptance/8d9718a408c2_repair_drafts.py`: `check`, `session`, `record`
- `tests/acceptance/8dabec592ff4_harness_audit_flags_hobbling_scaffolding_and_passes_clean_prompts.py`: `check`
- `tests/acceptance/8dc2c098dcd0_repair_synthesis.py`: `check`
- `tests/acceptance/8dcac096b495_the_active_diagnostics_issues_reach_the_working_session_as_one_harness_note_deduped_by_issue_set.py`: `check`, `_report`
- `tests/acceptance/8ddbf4f6d0e6_an_unattributed_user_turn_is_never_labelled_you_and_the_operator_door_marks_sender_operator.py`: `check`, `_app`, `_css`, `_who`, `_unmarked_user_paints`, `_run_who_cases`
- `tests/acceptance/8de21d60cc9e_knowledge_discover_arity.py`: `check`
- `tests/acceptance/8dec814f9034_selfevolve_semantic_abstraction.py`: `check`, `set_selfevolve`, `set_matrix_policy`, `queue`, `queue.call`, `_boom`, `_pipe`, `_scripted`, `_scripted.ss`, `_judge`, `_corpus_call`
- `tests/acceptance/8e3760aec385_deepseek_reasoning_replay.py`: `check`, `body`
- `tests/acceptance/8e9328f3b3a7_evo_tree_parses.py`: `check`
- `tests/acceptance/8eb2e61beeb5_team_models.py`: `check`, `FakeHandler`, `FakeHandler.__init__`, `FakeHandler._send`
- `tests/acceptance/8ebc5a8927b2_market_plugin_bundle.py`: `_StubSession`, `_StubSession.__init__`, `_StubSession.connected`, `_StubSession._connect_stdio`, `_StubSession.initialize`, `_StubSession.fetch_tools`, `_StubSession.close`, `check`, `by_id`, `catalog`, `skill_dir`, `clients`
- `tests/acceptance/8f2a6b1c4d70_a_cancelled_step_never_blocks_goal_completion.py`: `check`, `fresh`
- `tests/acceptance/8f3a1c07d5b2_oneline_row_never_overlaps_and_a_settings_save_never_lands_in_the_operator_overlay.py`: `check`, `read`
- `tests/acceptance/8f566b6eebf2_account_connectors_mail_and_calendar_in_the_catalogue_keys_names_only_scope_declared.py`: `check`, `raw`
- `tests/acceptance/8f5a2e162d35_market_catalog.py`: `check`, `write_local`, `_skill_zip`
- `tests/acceptance/8faa1984ee61_webhook_cli.py`: `check`, `Args`, `Args.__init__`, `run`, `run.fake_req`, `call_of`
- `tests/acceptance/8faa2a1a605b_failover_cost_accounted.py`: `check`, `stub_stream`, `stub_bare`
- `tests/acceptance/8fbc41737ef0_cli_contract.py`: `check`, `missing_from_usage`, `actions_of`, `flags_of`
- `tests/acceptance/8fce7d5916bd_quota_cooldown.py`: `check`, `_disabled`, `_429`
- `tests/acceptance/900c95e0d27b_tool_args_must_be_object.py`: `check`
- `tests/acceptance/9022704efa18_constellation_session.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/902b6f8e7aca_operational_policy_execution_intake.py`: `check`, `kinds`
- `tests/acceptance/903880d4ab55_policy_invalid_regex_report.py`: `check`, `_report`, `_spec`
- `tests/acceptance/9041ac882082_subagent_step_budget.py`: `check`, `_read`, `_stub_run`
- `tests/acceptance/904c27a0c610_the_no_arg_tool_index_always_lists_every_core_tool_and_grep_search_carries_its_required_pattern.py`: `check`
- `tests/acceptance/9063761dd8c2_tight_table_and_hard_right_edge.py`: `_read_deck`, `check`
- `tests/acceptance/9064fade0bec_connectors.py`: `_read_spa`, `_spa_tmp`, `check`, `write_catalog`, `conn_row`
- `tests/acceptance/9072ac6dbdbe_the_name_gate_accepts_every_tool_the_validator_knows_promoted_and_matrix_included.py`: `check`, `_boom`
- `tests/acceptance/9080f715761d_scrub_agent_clears_a_dangling_job_coordinator_that_is_not_also_a_worker.py`: `check`, `_seed`, `_job`, `_mentions`
- `tests/acceptance/90a12570e70c_repl_staging_scripts_are_gitignored_at_the_repo_root_so_a_stray_never_dirties_the_trunk.py`: `check`, `git`
- `tests/acceptance/90c3dc0da701_doubled_json_close_and_double_wrap.py`: `check`
- `tests/acceptance/90c6663d92aa_policy_overlay_is_not_agent_writable.py`: `check`
- `tests/acceptance/90c85e0d2352_telegram_preview_send.py`: `check`, `Rec`, `Rec.__init__`, `Rec.send_message`, `Rec.edit_message_text`, `Rec.delete_message`, `live`, `Boom`, `Boom.send_message`
- `tests/acceptance/90cae808d2b3_local_embedding_ref_routes_to_sentence_transformers_backend_and_never_falls_back_to_router_chat_default.py`: `check`, `FakeModel`, `FakeModel.__init__`, `FakeModel.encode`, `fake_post`, `BoomModel`, `BoomModel.__init__`, `BadEncode`, `BadEncode.__init__`, `BadEncode.encode`
- `tests/acceptance/912dd4419afe_session_jobs_run_forwards_on_event_to_spawn_fn_so_batched_child_frames_carry_the_session.py`: `check`, `fake_emit`, `_spawn`, `_collect`, `_spawn2`
- `tests/acceptance/9173d56d0754_autodebug_core_skill_is_mandatory_always_injected_and_names_the_central_register_outside_the_repo.py`: `check`
- `tests/acceptance/91965e5d71d1_family_checks.py`: `check`
- `tests/acceptance/91bb21f53c1b_git_branch_colors_and_history_paging.py`: `_read_spa`, `_spa_tmp`, `check`, `sh`
- `tests/acceptance/91c5a0d17e42_evolve_merge_commits_the_arch_restamp_so_the_target_checkout_ends_clean.py`: `check`, `_git`, `_write`, `_mk_repo`, `_branch`, `_add_pin`, `_env`, `_head`, `_porcelain`, `_show`, `_merge_head`
- `tests/acceptance/9201ba7f93b5_orbit_mobile_touch.py`: `_read_deck`, `check`
- `tests/acceptance/9218b20b4693_bad_session_id_is_refused.py`: `check`, `get`
- `tests/acceptance/9228f122cee1_harness_reload_is_the_lifecycle_twin_of_harness_restart_through_one_publish_owner.py`: `check`, `src`
- `tests/acceptance/924bd7995fe1_voice_status_names_the_engine_that_speaks_not_the_pack_engine.py`: `check`
- `tests/acceptance/926dce17a78d_anti_loop_iteration2_material_progress_batch_atomicity_per_hash_blocked.py`: `check`, `_call`, `_tool`, `_batch`, `run_turn`, `run_turn.fs`, `run_turn.fg`, `steers`, `stop`, `_mat`, `script_a`, `_mix`
- `tests/acceptance/92b8efbc2560_backup_entries_answers_from_a_sidecar_manifest_in_o_1_instead_of_decompressing_the_whole_snapshot_so_a_busy_disk_boot_cannot_starve_diagnostics_the_shipped_backup_script_writes_it.py`: `check`, `_clear_memo`, `_reset`, `_make_snapshot`, `_spy_open`
- `tests/acceptance/92c0a48ac166_metrics_rollup_compute_task_rate_cost_per_task_latency_percentiles_escalations_and_tool_error_rate_on_fixture_stores.py`: `check`, `write_json`, `_walk_sources`
- `tests/acceptance/92e1cf519451_job_deps.py`: `_read_deck`, `check`, `FakeHandler`, `FakeHandler.__init__`, `FakeHandler._send`
- `tests/acceptance/92eecaca3d71_admission_state_capacity.py`: `check`, `kinds`
- `tests/acceptance/92efbdba4660_fs_door_deny_single_truth.py`: `check`
- `tests/acceptance/92f443cda620_architect_stateless_wipe_drops_the_transcript_derived_context_meter_state_so_an_empty_chat_measures_empty.py`: `check`, `plant_stale_ctx`
- `tests/acceptance/92f9d2fcb3fc_blackboard_clear.py`: `_read_spa`, `_spa_tmp`, `check`, `src`
- `tests/acceptance/930623d7d77d_improvement_review.py`: `_read_spa`, `_spa_tmp`, `check`, `_read`, `_fake_batch`
- `tests/acceptance/93447f12f805_selfevolve_edge_errors.py`: `check`, `refused`, `make_draft`
- `tests/acceptance/9362bfa5578a_a_job_id_in_the_rendered_markdown_is_wired_to_open_the_job_thread.py`: `check`, `_read`
- `tests/acceptance/9369c83dc1dd_audit_chain_completeness.py`: `check`, `_lines`, `_rewrite`, `_forge`, `_append3`
- `tests/acceptance/93774768badc_search_providers.py`: `check`, `_with_clean_cfg`, `_Resp`, `_Resp.__init__`, `_Resp.read`, `_Resp.__enter__`, `_Resp.__exit__`, `_fake_urlopen`
- `tests/acceptance/93786fba7b9a_an_empty_tool_call_is_a_malformed_action_never_an_executed_tool_failure.py`: `check`
- `tests/acceptance/93ad19c8adfe_per_session_full_approval_writes_outside_workspace.py`: `check`, `fs_write`, `_boom`
- `tests/acceptance/93c4c3a79380_permissions_restore.py`: `_read_spa`, `_spa_tmp`, `check`, `row`, `overlay_text`
- `tests/acceptance/93c81b7537a6_restart_resume_skips_stale_turn_checkpoints_and_stale_interrupted_stamps_not_live_at_shutdown.py`: `check`, `_load`, `_active`, `_deliver`, `_reset`, `_mk_checkpoint`, `_mk_session`, `_skipped_why`
- `tests/acceptance/93dc2e98ba9f_eval_producer_observed_scores.py`: `check`, `fake_caller`
- `tests/acceptance/9421b41f91b2_gitgraph_lane_hue_stable.py`: `check`
- `tests/acceptance/942bbf5f790d_team_seed.py`: `_rb`, `check`
- `tests/acceptance/9492d704b44e_view_row_layout.py`: `_read_deck`, `_read`, `check`
- `tests/acceptance/94d1bdc3d0b0_miner_quality_reinjection.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `check`, `_read`
- `tests/acceptance/94f33e0cc176_tool_over_shell.py`: `check`, `_shell_desc`
- `tests/acceptance/95321bd2a517_offload_orphan_sweep.py`: `check`, `make_folder`, `live_session`
- `tests/acceptance/954843545b99_turn_duration_summary.py`: `_read_spa`, `_spa_tmp`, `check`, `_body`
- `tests/acceptance/959c3b20911c_rate_limit_policy.py`: `_repo`, `check`, `_fake_spec`
- `tests/acceptance/95d6710b71bb_memory_ablation.py`: `check`
- `tests/acceptance/95f4c5eabcd6_turn_lock_after_delete.py`: `check`, `_excepthook`, `_fake_chat_once`, `_consume`, `_fake_chat_once2`, `_broken_turn_end`, `_consume2`
- `tests/acceptance/960d7b82e0c4_a_routine_with_run_in_resident_fires_on_its_agents_own_session_and_a_tombstoned_resident_id_is_re_admitted.py`: `check`, `_FakeReg`, `_FakeReg.resolve`, `_drive`
- `tests/acceptance/96117668bf5c_evolve_forges_matrix.py`: `check`, `set_selfevolve`, `set_matrix_policy`, `forged_names`, `_pipe`, `_pending_matrix`
- `tests/acceptance/9652c71cfbb4_task_guidance.py`: `check`
- `tests/acceptance/9659b3bd726b_harness_path_probe_attach_detach.py`: `check`
- `tests/acceptance/967cf40eaef4_panel_resize.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/96985810bfd4_editor_tree_settings.py`: `_read_spa`, `_spa_tmp`, `check`, `_read`, `_cat_block`
- `tests/acceptance/96c22e8de4ce_a_harness_launched_subagent_gets_an_anchor_card_at_start_and_a_trace_loader_at_done.py`: `check`, `_read`
- `tests/acceptance/96cc517bda8e_webui_escaping.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/96d144fb3274_job_todos_close.py`: `check`, `read`
- `tests/acceptance/96ed67ac4653_turn_end_and_peer_wait_are_observable_a_durable_turn_ended_event_carries_the_stop_reason_and_a_blocked_agentcall_publishes_who_it_waits_for_since_when_and_how_it_ended.py`: `check`, `_read`, `_Pub`, `_Pub.__init__`, `_Pub.__enter__`, `_Pub.__exit__`
- `tests/acceptance/9735e7aaa98b_ledger_write_guard.py`: `check`, `shell_denied`, `fs_denied`
- `tests/acceptance/974f9b370067_closure_check.py`: `check`
- `tests/acceptance/97550aab010f_a_panel_data_failure_never_freezes_the_ui.py`: `_read_spa`, `check`, `fn`
- `tests/acceptance/978e051cfee3_orbit_feed.js`: `readAssets`, `setup`, `_startBuildWatch`
- `tests/acceptance/978e051cfee3_orbit_feed.py`
- `tests/acceptance/97b6c3a724f8_composer_tabs.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/97de9756217a_promise_guard_tail.py`: `check`, `main`
- `tests/acceptance/97f349176ef3_webui_rail_folds_and_chat_switch_stay_local_and_the_promoted_tool_catalogue_is_cached.py`: `check`, `_read`, `_fn`, `_boom`, `_fail_once`
- `tests/acceptance/97f9d049f822_harness_compose.py`: `check`, `contrast`
- `tests/acceptance/980d55dc160a_preview_survives_final_reply.py`: `_read_spa`, `_spa_tmp`, `check`, `grab`
- `tests/acceptance/9846032572ac_model_fallback_notice.py`: `_read_spa`, `_spa_tmp`, `check`, `_read`
- `tests/acceptance/98a22b5b88c3_goal_verification_ends_the_turn_and_never_leaves_the_chat_hanging.py`: `check`, `decide`
- `tests/acceptance/990d29d48278_tool_result_single_event.py`: `check`, `_Srv`, `_Srv.publish`, `_execute`, `_call`, `_results`, `_FakeGate`, `_FakeGate.registry`, `_FakeGate.registry.tool_names`, `_FakeGate.normalize_tool_args`, `_FakeGate.gated_call`
- `tests/acceptance/99353ceeb6d1_artifacts_registry_p6_and_sessions_registry_view.py`: `check`, `_read`, `_symlink_refused`, `_FakeHandler`, `_FakeHandler.__init__`, `_FakeHandler._send`
- `tests/acceptance/9968ff099cea_readback_session_boundary.py`: `check`, `_ws`, `_sess`
- `tests/acceptance/9999e4a8b97e_nucleous_git_c.py`: `check`, `denied`, `allowed`
- `tests/acceptance/99df9402ac71_chat_full_width.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/9a258f0a0a2c_constellation.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/9aa2b5ffd6f9_bench_compare.py`: `check`, `_read`
- `tests/acceptance/9aaea934e791_reader_tool_path_deny.py`: `check`, `denied`, `open_`
- `tests/acceptance/9afb7c649e17_model_sync.py`: `check`, `read`, `mk_session`, `sess_model`, `agent_model`
- `tests/acceptance/9b0270175ec3_workspace_cli.py`: `check`, `Args`, `Args.__init__`, `run`, `run.fake_req`, `one`
- `tests/acceptance/9b203ead5aa8_repair_window_runs.py`: `_read_spa`, `_spa_tmp`, `check`, `draft`
- `tests/acceptance/9b44f31c1854_worker_shutdown.py`: `check`, `_src`
- `tests/acceptance/9b5242deae24_telegram_notify_operator_scheduler_deliveries_reach_the_operator_chat_false_when_unconfigured.py`: `check`, `FakeClient`, `FakeClient.__init__`, `FakeClient.send_message`
- `tests/acceptance/9b703c5efab6_a_steer_arriving_during_the_final_model_call_is_applied_before_the_turn_closes.py`: `check`, `run_turn`, `run_turn.fake_stream`, `applied`
- `tests/acceptance/9b81cbe68049_selfevolve_visibility.py`: `_read_spa`, `_spa_tmp`, `check`, `write_draft`, `run_js`, `dry_run`
- `tests/acceptance/9b8facc3373d_interrupt_classify.py`: `_repo`, `check`, `_sess`
- `tests/acceptance/9b9cedce56e5_org_parallel_schedule.py`: `check`, `_rec_one`, `_mkjob`, `_mkjob._seed`, `_subs_for`, `_sessions`, `_times`, `_clear`, `_read`
- `tests/acceptance/9bbb8361f46c_store_python_fold.py`: `check`, `verdict`
- `tests/acceptance/9bcaf9b91ab2_closing_work_and_scoped_stop.py`: `_read_spa`, `_spa_tmp`, `check`, `gated_ok`, `_action`, `FakeStream`, `FakeStream.__init__`, `FakeStream.__call__`, `run_turn`
- `tests/acceptance/9c09d34083c7_fresh_install_seeds_a_default_role_md_for_architect_and_telegram_residents_non_destructive.py`: `check`
- `tests/acceptance/9c1d0f2a7b34_the_lifecycle_cap_limits_are_declared_in_the_schema_so_the_unknown_key_check_is_silent.py`: `check`
- `tests/acceptance/9c26132379ee_harness_evidence.py`: `step`, `rec`, `Evidence`, `Evidence.test_candidate_needs_successful_execution`, `Evidence.test_record_does_not_invent_success_for_missing_outcome`, `Evidence.test_blank_diagnostics_keep_tool_exit_failure_classes`, `Evidence.test_full_goal_is_identity_not_editor_excerpt`, `Evidence.test_explicit_model_mismatch_is_incomparable`, `Evidence.test_workspace_relative_deliverables_survive_scratch_roots`, `Evidence.test_session_and_live_digest_provenance_is_not_a_run_snapshot`, `Evidence.test_atomic_saves_allow_concurrent_writers`, `Evidence.test_atomic_saves_allow_concurrent_writers.synchronized_replace`, `Evidence.test_save_uses_shared_writer_and_preserves_old_file_on_failure`
- `tests/acceptance/9c4603c68ba2_readback_turn_attribution.py`: `check`, `_fresh`, `_paths`
- `tests/acceptance/9c4c871d6c50_crlf_diff_rows.py`: `check`, `sh`
- `tests/acceptance/9c4e1a7b2d30_goal_judge_inventory_is_not_truncated_before_the_trees_that_matter.py`: `check`, `build_workspace`
- `tests/acceptance/9c4e5e05c684_env_hot_reload.py`: `EnvHotReload`, `EnvHotReload.setUp`, `EnvHotReload.tearDown`, `EnvHotReload.write`, `EnvHotReload.test_edited_key_is_used_without_restart`, `EnvHotReload.test_read_secret_sees_the_edit_after_the_throttle`, `EnvHotReload.test_value_injected_by_the_environment_is_never_overwritten`, `EnvHotReload.test_key_removed_from_the_file_is_dropped`, `EnvHotReload.test_a_quoted_export_line_is_understood`
- `tests/acceptance/9c4f2a1b3d6e_subagent_restart_safety_park_sweep_collect_honesty.py`: `check`
- `tests/acceptance/9c53b7e999f9_job_chip_opens_thread_from_anywhere_with_hover_job_summary_terminal_linkifies_job_ids_ringless_rail_rows_keep_a_hidden_slot.py`: `check`, `_read`
- `tests/acceptance/9c7ebb92450e_stt_send_race.py`: `_read_spa`, `_spa_tmp`, `check`, `main`
- `tests/acceptance/9c7f5187b894_a_restart_never_kills_a_turn_durable_checkpoint_drain_park_silent_continuation.py`: `check`, `read`
- `tests/acceptance/9cbb1377f3b9_env_card_shell.py`: `check`, `_shell_line_with`, `touch`, `_boom`
- `tests/acceptance/9cdf43c33330_the_agency_agents_default_clone_path_is_third_parties_relok.py`: `check`, `main`
- `tests/acceptance/9ce26e7c61e5_matrix_lifecycle.py`: `check`
- `tests/acceptance/9d1f7a3c5e82_no_acceptance_pin_sets_the_dead_longrun_data_env_name.py`: `check`
- `tests/acceptance/9d27f74a2eb6_third_correction.py`: `check`
- `tests/acceptance/9d2f6b1c4e87_a_verified_goal_survives_an_emptied_plan.py`: `check`, `fresh_verified_goal`
- `tests/acceptance/9d3c9f438c52_host_exec_destructive_guard.py`: `check`
- `tests/acceptance/9d41b72386dc_the_message_stamp_carries_the_wall_clock_of_the_viewer_timezone.py`: `check`, `_fn`, `_stamp_text`
- `tests/acceptance/9d8799535dee_no_backup_files_in_src.py`: `check`, `_offenders`, `main`
- `tests/acceptance/9da535daeab4_subagent_parallel_cap_zero_means_no_cap.py`: `check`, `write_cfg`
- `tests/acceptance/9dbe8e0e8374_a_stale_reply_voice_catalogue_never_silences_a_reply_and_a_blocked_autoplay_is_surfaced.py`: `_read_spa`, `_body`, `check`
- `tests/acceptance/9e455f726ab8_agents_jobs_floating_panel_provider_verdict_visible_menu_font_matches_parent.py`: `check`, `_read`
- `tests/acceptance/9e4c7a1f6b25_completed_goal_skips_turn_verify.py`: `check`
- `tests/acceptance/9e4ed26f0f8d_dsml_argument_dialects.py`: `check`
- `tests/acceptance/9e9f9719457e_explicit_grant_guard.py`: `check`, `_grant`
- `tests/acceptance/9ea50d885c3f_round2.py`: `_read_console`, `check`, `read`
- `tests/acceptance/9ed26f5456da_research_frontier_harnesses_2026_12_29_report_is_citable_from_the_archive.py`: `check`, `main`
- `tests/acceptance/9ed81e7c03e3_the_system_prompt_hardcodes_the_autogoal_hygiene_sweep_and_the_rule_that_a_tool_is_trusted_only_after_a_session_exercises_it.py`: `check`
- `tests/acceptance/9edf9047f49e_gate_baselines_atomic.py`: `check`, `_patch`, `_patch.rec`, `_patch.restore`, `_boom`
- `tests/acceptance/9ee0ffabf9d9_provider_failfast.py`: `check`, `_FakeSock`, `_FakeSock.close`, `_unreachable`
- `tests/acceptance/9f016c066b20_custom_views.py`: `_read_deck`, `_read`, `check`
- `tests/acceptance/9f1c4d7a2b60_tool_frames_are_deduped.py`: `check`, `_pos`
- `tests/acceptance/9f21c4a8d3e7_diagnostics_auto_triggers.py`: `check`, `main`, `main._Err`, `main.flaky_publish`, `main.off_get`
- `tests/acceptance/9f2c41ab7d08_fs_link_outside_workspace.py`: `test_prompt_forbids_linking_outside_workspace_paths`, `test_prompt_still_allows_workspace_relative_and_absolute`
- `tests/acceptance/9f335653b65f_index_freshness.py`: `check`, `_boom`
- `tests/acceptance/9f3a1b6c47d2_a_close_cannot_say_remains_nothing_while_an_undisposed_unmerged_branch_exists.py`: `check`
- `tests/acceptance/9f44a624a35a_failure_cause.py`: `check`
- `tests/acceptance/9f5596ac9596_quickstart_windows.py`: `read`, `check`
- `tests/acceptance/9f82f7615ae1_proc_cmdline_deny.py`: `check`, `denied`, `open_`
- `tests/acceptance/9f8ddd4b6e5b_peek_repeat_identity_masks_volatile_dressing_and_warn_note_carries_self_observation_directive.py`: `check`, `_call`, `_peek`
- `tests/acceptance/9fa404245049_telegram_shows_the_webui_turn_footer_the_canonical_chat_final_reply_the_visible_verifier_audit_notes_and_the_goal_verdict_row.py`: `check`, `Rec`, `Rec.__init__`, `Rec.send_message`, `Rec.edit_message_text`, `Rec.delete_message`, `Rec.send_chat_action`
- `tests/acceptance/9fb7775c1eaa_pin_authoring_lint_flags_new_text_freeze_pins.py`: `check`, `_fixture`
- `tests/acceptance/9fc89e50205a_evolve_verbs_resolve_a_live_experiment_worktree_through_its_git_registration_when_the_configured_worktrees_root_holds_none.py`: `check`, `_git`, `call`
- `tests/acceptance/9ff87ca8f2a6_slash_thread_feedback.py`: `_read_spa`, `_spa_tmp`, `check`, `_between`
- `tests/acceptance/_prompt_source.py`: `prompt_text`, `prompt_flat`, `prompt_file`, `_read`
- `tests/acceptance/a01a68c12cc7_skill_audit_reports_broken_links_and_self_referential_link_loops.py`: `_repo`, `check`, `_write_skill`, `_link`, `_audit`, `_norm`
- `tests/acceptance/a020886e6c0b_restore_trunk_restores_a_byte_identical_dirty_file_and_refuses_one_with_unique_edits.py`: `check`, `git`, `write`, `read`
- `tests/acceptance/a061192d2145_optimizer_cross_session_evidence.py`: `check`
- `tests/acceptance/a0703591b92c_the_archify_detail_diagram_is_1_1_with_the_code_tree.py`: `test_arch_diagram_1to1`
- `tests/acceptance/a0824f3d34d4_docs_inventory.py`: `check`, `read`
- `tests/acceptance/a09731adb484_the_harness_wip_notice_gives_a_phantom_dir_the_only_remedy_that_works_never_git_salvage_worktree_remove.py`: `check`
- `tests/acceptance/a0b356302e3b_a_completed_but_unverified_goal_stays_visible_and_git_object_citations_are_not_missing_files.py`: `check`, `_read`
- `tests/acceptance/a0e3a2258f90_explicit_model_beats_cascade.py`: `test_explicit_model_gated`, `test_cascade_still_active_when_unpicked`
- `tests/acceptance/a111e4cbd48e_deck_nav.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `_read`, `check`
- `tests/acceptance/a11d515d7487_run_clears_stale_stop.py`: `check`, `_stop_then_finish`
- `tests/acceptance/a12b34c56d78_auto_sched_permission_mode.py`: `check`
- `tests/acceptance/a12ed33b8485_session_path_copy.py`: `_read_spa`, `check`, `row`, `js_body`
- `tests/acceptance/a13224f6fb4c_salvage_recovers_a_dead_session_worktree_wip_into_a_commit_plus_a_review_note.py`: `check`, `git`, `_mk_repo`
- `tests/acceptance/a13b688a0617_egress_allowlist.py`: `check`
- `tests/acceptance/a1983ec7c099_live_voice_silent_death.py`: `_read_spa`, `_spa_tmp`, `check`, `between`
- `tests/acceptance/a1b2c3d4e5f6_batch_subjob_carries_worktree_to_coder_spawn.py`: `check`, `fake_spawn`, `fake_collect`
- `tests/acceptance/a1b7590e4dfa_skill_secret_value_screen.py`: `check`, `kinds`
- `tests/acceptance/a1cec1deb103_the_transcription_model_is_a_settings_key_with_a_live_picker_and_the_voice_overlay_is_its_one_writer.py`: `check`, `_StubWorker`, `_StubWorker.__init__`, `_StubWorker.stop`, `_StubWorker.transcribe`, `_fake_get_worker`
- `tests/acceptance/a202cea80614_a10_copy_icon_per_chat_item.py`: `_read`, `check`, `_rule_block`
- `tests/acceptance/a2214b96efd4_attached_panes_and_fitted_columns.py`: `_read_deck`, `check`
- `tests/acceptance/a22178adc2ef_pure_checker_defect_fixes.py`: `check`
- `tests/acceptance/a25c20261229_no_progress_auto_continues_while_steps_open.py`: `check`, `dec`
- `tests/acceptance/a2d7865d6dd4_golden_set_for_agent_answers_grounds_reference_answers_at_threshold.py`: `check`
- `tests/acceptance/a2fb95a3b02b_budget_simulator_program.py`: `check`, `close`, `kinds`
- `tests/acceptance/a30e2cd82267_tool_catalog_resolves.py`: `check`, `resolves`, `dead_dispatch`
- `tests/acceptance/a34b4e18c248_stdlib_only_core.py`: `check`, `_third_party`, `scan`
- `tests/acceptance/a36188345680_scope_coherence.py`: `_read_deck`, `check`, `_fn`
- `tests/acceptance/a36622d297bc_the_chat_model_label_says_default_or_session_override_and_loadmodels_never_persists_an_undeclared_fallback.py`: `check`, `read`, `fn_body`
- `tests/acceptance/a3684da68101_tool_contracts.py`: `check`, `schema`
- `tests/acceptance/a36d67d0b0d1_mobile_approval_pill_tap_toggles_full_never_ask_with_confirm.py`: `check`, `_read`
- `tests/acceptance/a389bd7cf313_contract_suite.py`: `check`, `control`, `_gated`, `case`, `_approve_all`
- `tests/acceptance/a391e8df4e3f_policy_shadowed_rules.py`: `check`, `_report`, `_live`
- `tests/acceptance/a3a404f97cc7_inflight_resume_failure_persists_an_error_reply_and_a_terminal_reason.py`: `check`, `_drive`, `_drive._boom`, `_drive._ensure`
- `tests/acceptance/a3c73837efe6_batch_no_silent_drop.py`: `_fake_create`, `_fake_run`, `check`
- `tests/acceptance/a3f1a74a2726_tool_arg_contract.py`: `check`
- `tests/acceptance/a4708074b4f5_chat_start.py`: `ChatStart`, `ChatStart.setUpClass`, `ChatStart.tearDownClass`, `ChatStart.request`, `ChatStart.test_authentication_and_validation`, `ChatStart.test_turn_frames_reach_the_shared_feed_with_a_terminal`, `ChatStart.test_fixture_uses_an_empty_private_skill_catalog`, `ChatStart.test_concurrent_retry_accepts_one_turn_and_rejects_other_payload`, `ChatStart.test_fast_turn_is_reported_finished_on_retry`, `ChatStart.test_missing_reply_is_persisted_as_failure`, `ChatStart.test_worker_error_is_visible_and_terminal`, `ChatStart.test_tool_event_published_twice_is_deduplicated_with_turn_id`, `ChatStart.test_retry_of_first_queued_session_turn_remains_identifiable`, `ChatStart.test_replay_pages_are_ordered_and_bound_to_high_water_mark`, `ChatStart.test_shared_feed_replays_and_then_delivers_live_events_once`, `ChatStart.test_shared_feed_replays_and_then_delivers_live_events_once.read_event`, `ChatStart.test_z_ten_distinct_turns_overlap_and_finish`
- `tests/acceptance/a4a10213eee8_harness_library_integrity.py`: `Integrity`, `Integrity.setUp`, `Integrity.add`, `Integrity.test_canonical_index_ignores_valid_stale_cache`, `Integrity.test_relevance_zero_and_cap`, `Integrity.test_nested_components_preserve_same_basename`, `Integrity.test_unsafe_component_paths_and_sources_refused`, `Integrity.test_concurrent_same_id_has_unique_staging_and_one_winner`, `Integrity.test_concurrent_same_id_has_unique_staging_and_one_winner.copying`, `Integrity.test_retrieval_full_text_and_provenance_for_flat_and_nested`, `Integrity.test_retrieval_refuses_oversize_binary_and_small_total_budget`, `Integrity.test_retrieval_rejects_traversal_unlisted_and_symlinks`, `Integrity.test_index_ignores_staging_symlink_and_invalid_metadata`, `Integrity.test_loo_reports_availability_not_measurement`, `Integrity.test_maximum_nested_depth_is_retrievable`, `Integrity.test_source_symlink_swap_after_validation_is_refused`, `Integrity.test_source_symlink_swap_after_validation_is_refused.swapped`, `Integrity.test_concurrent_distinct_entries_are_all_indexed`, `Integrity.test_deep_json_metadata_refused_without_exception`, `Integrity.test_aggregate_hard_cap_refuses_complete_bundle`, `Integrity.test_nonregular_component_and_symlink_domain_refused`
- `tests/acceptance/a4f78488e248_status_hint.py`: `check`, `stub`
- `tests/acceptance/a4ff0c4daa37_editor_restoretabs_prunes_not_a_file_saved_tabs_from_localstorage_with_single_status_and_no_toast_spam_while_clicked_open_keeps_its_toast.py`: `check`, `fn_body`
- `tests/acceptance/a5182b618983_scratch_only_deliveries_never_repo_root.py`: `check`
- `tests/acceptance/a51ddfe61297_approval_review_package_and_resumable_checkpoint.py`: `test_package_and_decisions`, `test_checkpoint_restore_and_gate`, `test_restore_missing_package_version_fails_closed`, `test_needs_gate_exception_fails_closed`, `test_needs_gate_exception_fails_closed.Boom`, `test_needs_gate_exception_fails_closed.Boom.__str__`, `test_package_caps_unbounded_evidence`, `test_validate_decision_role_and_policy_version`
- `tests/acceptance/a526a617bbaf_skill_retrieval_closure_quality.py`: `check`
- `tests/acceptance/a54de72b9855_model_menu_width.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/a5737562cde8_the_git_commit_selection_toolbar_wraps_whole_controls_and_the_wip_card_owner_chips_yield_to_the_branch_name.py`: `check`, `rule`, `phone`
- `tests/acceptance/a589fa0a64c4_compaction_manifest.py`: `check`
- `tests/acceptance/a58f0473fb4c_webhooks.py`: `_read_spa`, `_spa_tmp`, `check`, `_src`, `deliver`, `_raises`, `_fake_create`, `_fake_dispatch`
- `tests/acceptance/a58f67597c71_deliverable_location.py`: `_repo`, `check`, `ws`, `gaps_of`
- `tests/acceptance/a5964c3237bd_the_token_efficiency_checker_prices_the_four_sol_pi_mechanisms_that_cut_recorded_token_traffic_and_api_cost.py`: `check`, `near`
- `tests/acceptance/a5c36f912da4_evolve_carries_mined_purpose.py`: `check`
- `tests/acceptance/a5de3946f0c6_local_optimizer.py`: `check`
- `tests/acceptance/a5eb38eee5d7_evolve_case_gate.py`: `check`, `runner_for`, `runner_for.run`, `proposal`, `recording_runner`
- `tests/acceptance/a5ed1dab5ed2_the_git_graph_repaints_in_place_and_keeps_its_controls_wired.py`: `check`
- `tests/acceptance/a5faf9857393_english_codebase_rule.py`: `check`, `main`
- `tests/acceptance/a61eb1fc3227_delegated_job_handoff_carries_the_calling_agent_a_structured_result_not_only_a_digest.py`: `check`, `_fake_deliver`
- `tests/acceptance/a61ef474fc90_the_battery_default_job_count_leaves_desktop_headroom_and_runs_at_reduced_priority.py`: `check`, `dryrun`
- `tests/acceptance/a632572b94c1_checker_conformance.py`: `check`, `_fn_name`, `write_calls`, `longrun_imports`, `violations`
- `tests/acceptance/a63949d17f06_the_vision_capability_probe_respects_longrun_offline_so_the_prompt_render_path_opens_no_socket.py`: `check`, `_Forbidden`, `_no_network`, `_no_network.cc`, `_no_network.connect`, `_LocalProvider`
- `tests/acceptance/a65160dcbe7d_checkpoint_route.py`: `check`, `_read`
- `tests/acceptance/a66a81d7f6dd_promotion_canary.py`: `check`, `_sha`, `_heldout_dir`
- `tests/acceptance/a68d199e4a36_the_composer_generate_opens_a_two_step_editor_with_a_format_selector.py`: `check`
- `tests/acceptance/a696772be592_queue_theme_links_ctx.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/a69e3d8257f4_scm_branch_worktree_lifecycle.py`: `check`, `git`
- `tests/acceptance/a6a5f3eee15a_turn_activity.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/a6b764e0a2d5_a_failing_matrix_tool_runs_exactly_once_and_reports_its_own_error.py`: `_boom`, `main`, `main._two`
- `tests/acceptance/a6d41c33528f_mcp_fetch_tools_retries_transient_http_transport_errors_bounded.py`: `check`, `_http_error`, `_connection_error`, `StubSession`, `StubSession.__init__`, `StubSession._http_call`, `_recovers`
- `tests/acceptance/a6e4ba320450_skill_memory_sparse_eval.py`: `check`, `close`, `kinds`
- `tests/acceptance/a6ed55e0e08d_stt_default_model_has_one_owner_and_the_language_is_pinned_on_short_utterances.py`: `check`
- `tests/acceptance/a6f53c16a8b0_capabilities_awareness_context_block.py`: `check`
- `tests/acceptance/a710a7b36593_a_spawned_subagent_inherits_the_parent_run_remaining_token_budget_as_its_ceiling.py`: `check`, `_budget_cfg`, `_restore`, `_fake_router`, `_ev`, `_read`
- `tests/acceptance/a7231e0c1e17_rail_jumps_and_agent_bar.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/a7252b33808e_the_loop_drains_the_typed_session_inbox_at_step_boundaries_rendering_by_kind_and_the_turn_start_keeps_a_fresh_stop_clearing_only_a_stale_abort.py`: `check`
- `tests/acceptance/a75436e05000_evolve_generic_self_conflict.py`: `check`, `_git`, `_mk_repo`
- `tests/acceptance/a75f9cd19d84_benchmark_runners.py`: `check`, `FakeAdapter`, `FakeAdapter.__init__`, `FakeAdapter.create_agent`, `FakeAdapter.send_task`, `FakeAdapter.backup_session`, `FakeAdapter.restore`, `FakeAdapter.delete_agent`, `FakeAdapter.docker_args`, `FakeAdapter.provenance`
- `tests/acceptance/a760c7edfc2e_paperclip_docs.py`: `check`, `_read`, `_missing`
- `tests/acceptance/a7617c9bad14_read_tool_workspace_boundary.py`: `check`, `decision`
- `tests/acceptance/a78904553a31_python_run_executes_in_the_session_workspace_resolved_like_other_tools.py`: `check`, `fake_run`
- `tests/acceptance/a7a1a62cd831_artifacts_and_workspace_sync.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `check`, `row`
- `tests/acceptance/a7a58dfa0ecd_mobile_free_chip_wrap.py`: `_read_spa`, `_spa_tmp`, `check`, `media_block`
- `tests/acceptance/a7ace010cc65_rewind_ui.py`: `_read_spa`, `_spa_tmp`, `_read`, `check`
- `tests/acceptance/a7b70e11b0a4_goal_persistence.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/a7c19e4d6b02_goal_mode_allows_a_direct_answer_for_a_knowledge_only_goal_instead_of_todo_ceremony.py`: `check`
- `tests/acceptance/a7c3e91f04b2_readback_does_not_claim_nothing_written_for_a_file_from_the_previous_round_of_the_chain.py`: `check`, `_msgs`, `_write`, `_state`
- `tests/acceptance/a7caaeb3647a_replay_note.py`: `check`
- `tests/acceptance/a81b48468504_slash_catalog.py`: `check`, `read`
- `tests/acceptance/a840a092d341_a_turn_with_prior_failed_blocks_does_not_stop_on_the_first_successful_repeat_steer_because_the_successful_chain_has_its_own_counter.py`: `check`, `_call`, `run_turn`, `run_turn.fake_stream`, `run_turn.fake_gated`, `steers`, `stop_reason`, `script_a`
- `tests/acceptance/a8618d4c50ad_cycle_tax.py`: `CycleTax`, `CycleTax.setUp`, `CycleTax.editor`, `CycleTax.runner`, `CycleTax.test_dry_run_carries_an_empty_bill_not_a_missing_field`, `CycleTax.test_editor_usage_is_summed_once_per_call`, `CycleTax.test_probe_spend_is_read_from_the_run_record`, `CycleTax.test_a_record_without_tokens_is_not_counted_as_free`, `CycleTax.test_the_durable_ledger_row_carries_the_bill`, `CycleTax.test_an_editor_that_reports_no_usage_is_not_invented`, `CycleTax.test_an_editor_that_reports_no_usage_is_not_invented.bare`
- `tests/acceptance/a8766c2ff6bc_subagent_control_and_steer.py`: `_Rec`, `_Rec.__init__`, `check`, `_patch`, `_fake_control`
- `tests/acceptance/a8874219536a_shell_wrappers.py`: `check`, `pure`
- `tests/acceptance/a89c7a3ca930_rail_tree_fix_toggle_hierarchy_menus.py`: `check`, `_read`
- `tests/acceptance/a8b144099f66_compaction_taint.py`: `check`, `_kinds`, `_roundtrip`
- `tests/acceptance/a8bda675a037_a_repeated_minting_tool_call_never_executes_twice_the_recorded_result_is_returned_and_a_different_next_call_proceeds.py`: `check`, `_tool`, `run_turn`, `run_turn.fake_stream`, `run_turn.fake_gated`
- `tests/acceptance/a8bf7670167c_policy_proof_resolves.py`: `check`
- `tests/acceptance/a8c1da27bdf6_ui_cot_slash_camera.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `_read`, `check`, `_fn`
- `tests/acceptance/a90ea3e6655d_context_session.py`: `check`, `fake_llm`, `mk`, `_fake_compact`
- `tests/acceptance/a9273ae2fc8d_stt_warm_worker.py`: `_read_spa`, `_spa_tmp`, `check`, `read`
- `tests/acceptance/a95b6ed6f922_abort_stop.py`: `_read_spa`, `_spa_tmp`, `check`, `_read`, `_fn`
- `tests/acceptance/a99c39efdcb6_promote_linked_image.py`: `_read_spa`, `_spa_tmp`, `check`, `fn`
- `tests/acceptance/a9a41f9136de_optimizer_snapshot_rows_first.py`: `check`
- `tests/acceptance/a9ce7261b045_handoff_policy_directed_edges_budgets_typed_io_scoped_forwarding.py`: `test_undeclared_topology_denies`, `test_declared_edge_allows`, `test_wildcard_lane`, `test_hop_budget`, `test_typed_payload`, `test_scoped_forward`
- `tests/acceptance/a9db357246de_meter_budget_and_hint_block_are_surfaced_to_the_model.py`: `check`
- `tests/acceptance/aa1132bd4629_a_message_from_another_session_is_attributed_at_every_persistence_and_render_surface_transcript_meta_history_log_header_steer_fold_and_the_webui_label.py`: `check`, `_fake_dispatch`
- `tests/acceptance/aa1e86ffcdf2_negated_artifact.py`: `check`
- `tests/acceptance/aa3d56ace414_governance_stage_owners_map_names_the_interpreter_of_every_guardrail_stage.py`: `check`
- `tests/acceptance/aa6f6bc72060_evo_parallel_safe.py`: `check`, `_git`, `_mk`, `_dup`
- `tests/acceptance/aa8b990029ad_a_repeated_read_call_past_the_refusal_cap_is_answered_from_the_recorded_result_without_re_executing_resetting_or_fresh_nudge_prose_and_a_different_call_proceeds.py`: `check`, `_tool`, `prog`, `run_turn`, `run_turn.fake_stream`, `run_turn.fake_gated`, `_count`, `read_i`
- `tests/acceptance/aaa3d4e2d948_arg_filter_glob.py`: `_repo`, `check`, `_fake_spec`
- `tests/acceptance/ab4aee7c97ae_the_peer_completion_notice_is_delivered_once_even_across_a_restart.py`: `check`, `_fake_deliver`
- `tests/acceptance/abe7490f186c_cli_doc_coverage.py`: `check`, `missing_from`, `dead_verbs`, `tracked_docs`, `dead_subactions`
- `tests/acceptance/ac20602bcf9d_a_subagent_nests_only_when_its_card_binds_and_the_bind_anchor_is_a_direct_child_of_the_card_body.py`: `check`, `_read_spa`, `_node_proof`
- `tests/acceptance/ac3ca294a3f3_every_in_process_provider_s_tool_is_known_to_the_parse_path_and_its_namespace_counts_as_built_in.py`: `check`, `_card`, `_validator`
- `tests/acceptance/ac4700d1112f_codebase_index.py`: `_read_spa`, `_spa_tmp`, `check`, `_mkws`
- `tests/acceptance/ac54eb79e627_model_label_priority.py`: `_read_deck`, `check`
- `tests/acceptance/aca5e3401371_two_concurrent_batteries_serialize_on_one_host_lock.py`: `check`, `run_battery`
- `tests/acceptance/acaf33addbb5_evidence_lifecycle.py`: `_read_spa`, `_spa_tmp`, `check`, `_fresh`
- `tests/acceptance/acc5e2f4f085_docs_guard.py`: `check`, `written`
- `tests/acceptance/ace047fccddf_an_autodebug_cluster_at_the_graduation_threshold_is_flagged_graduation_required.py`: `check`, `entry`, `entry_hhmm`
- `tests/acceptance/ad35cd6329db_skill_proposal_apply.py`: `_read_spa`, `_spa_tmp`, `check`, `make_draft`
- `tests/acceptance/ad35f783de89_matrix_identity_loading.py`: `check`, `write`
- `tests/acceptance/ad4489e7828c_coqui_xtts_reply_voice_warm_worker.py`: `_read_spa`, `check`, `read`
- `tests/acceptance/ad4b0a4bc99f_shell_workspace_boundary.py`: `check`, `classify`
- `tests/acceptance/ad56a67865aa_evo_diff_hint.py`: `check`, `_git`
- `tests/acceptance/adb0e3c06777_ui_fidelity.py`: `_read_console`, `_read_spa`, `_spa_tmp`, `_read`, `check`, `_fn`
- `tests/acceptance/add4ec784bf3_plan_rows_deps_hover_only_peek_evidence_compact_detail.py`: `check`, `src`, `body_of`
- `tests/acceptance/addeed2bc026_not_found_result_note_lists_existing_objects_instead_of_retrying_guessed_ids.py`: `check`, `src`
- `tests/acceptance/ae151481b966_stop_drains_the_session_queue_even_when_the_stopped_turn_was_already_gone_server_side.py`: `check`, `_read_spa`, `_block`
- `tests/acceptance/ae1d1c49b8d5_the_determinism_checker_computes_a_determinism_index_and_reproducibility_rate_from_a_replayed_run_record.py`: `check`, `in_unit`
- `tests/acceptance/ae24bac7c280_embed_chunks_token_length_guard_excludes_over_limit_rows_by_name_with_cause_and_never_poisons_the_batch_while_signature_and_return_count_stay_unchanged.py`: `check`, `fake_embed_texts`
- `tests/acceptance/ae7244400dc7_parse_status_last_declaration.py`: `check`
- `tests/acceptance/ae7aaba22953_mcp_boot_connects_in_parallel_with_identical_sessions_and_config_order.py`: `check`, `fake_connect_http`, `fake_init`, `fake_fetch`
- `tests/acceptance/ae91928ccace_missing_arg_hint.py`: `check`
- `tests/acceptance/aec7730c1071_the_git_graph_row_has_no_expand_collapse_chevron_column_the_whole_row_toggles.py`: `check`, `read`
- `tests/acceptance/aed8dfba7702_a_routine_fires_in_a_detached_session_and_hands_its_result_off_as_a_typed_handoff.py`: `check`, `_read`, `_FakeReg`, `_FakeReg.resolve`
- `tests/acceptance/aef5ae14da98_deliberation_frontier_transfer.py`: `check`, `kinds`
- `tests/acceptance/af04ecd940d5_audit_chain.py`: `check`, `_lines`, `_rewrite`, `_raw`
- `tests/acceptance/af4cd7a96ee7_outcome_rubric_grader_loop_with_revision_budget_and_webhook_payload.py`: `check`
- `tests/acceptance/af5603e90167_empty_output_is_said.py`: `check`
- `tests/acceptance/af8ba550a7f5_compaction_guard.py`: `check`, `fake_llm`, `_repo_file`
- `tests/acceptance/afae8db96305_a_delivered_harness_turn_opens_its_own_turn_group_in_the_chat.py`: `check`
- `tests/acceptance/afcb4a55124a_telegram_media_ingest_photo_voice_video_document_reach_the_turn.py`: `check`, `FakeClient`, `FakeClient.__init__`, `FakeClient.get_file`, `FakeClient.download_file`, `FakeClient.send_message`, `FakeClient.send_chat_action`, `_fake_start`, `_fake_transcribe`, `_spy_store`, `_send`
- `tests/acceptance/aff2ab128874_harness_record_conduct_completion.py`: `check`
- `tests/acceptance/affe6d9ee3a6_genai_semconv_span_mapping_and_metric_records.py`: `test_span_names`, `test_attributes_allowlist`, `test_metrics_and_join`, `test_duration_metric_is_seconds`, `test_join_key_rejects_non_hex_trace_id`
- `tests/acceptance/b02ce715d8bc_project_kebab_menu_with_workspace_locked_new_session_agent_and_shared_upper_level_group_sort.py`: `check`, `_read`
- `tests/acceptance/b032a1b2c3d4_nesting_depth_unrestricted.py`: `check`
- `tests/acceptance/b035f4860a3d_evolve_merge_verifies_result_before_reporting_ok.py`: `check`, `git`, `make_repo`, `env`, `write`, `head`
- `tests/acceptance/b03703703703_self_tools_no_workspace_echo.py`: `_tools_of`, `main`
- `tests/acceptance/b0844a242519_ui_icons.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/b08c77f0b0c8_authoring_lint_is_a_gate_on_new_or_modified_gate_lane_pins.py`: `check`, `g`
- `tests/acceptance/b0aa3e8e5383_batch_shape_readonly_gate_voice.py`: `_read_spa`, `_spa_tmp`, `check`, `_read`
- `tests/acceptance/b0ae98c5fa24_every_in_process_tool_provider_is_visible_to_the_parse_path_name_check.py`: `check`
- `tests/acceptance/b0be5fe0835e_the_job_thread_renders_because_every_helper_it_uses_is_imported.py`: `check`, `_strip_strings`, `_strip_strings.repl`, `_free`
- `tests/acceptance/b0dcffe69dbf_failed_call_freshness.py`: `check`, `_call`, `_genuine`, `_success`, `_blocked`, `_run_turn`, `_run_turn.fake_stream`, `_run_turn.fake_gated`, `_closure_fired`
- `tests/acceptance/b10c20261229_reset_before_delegate_single_canonical_rule.py`: `check`, `read`
- `tests/acceptance/b121cf9efef4_ledger_episodes_contract.py`: `check`
- `tests/acceptance/b133cba1b2d2_approval_trim_keeps_pending.py`: `check`, `capped`
- `tests/acceptance/b1379e55c8e9_webui_six_fixes_toggle_attach_rules_git_plan_markdown_editor.py`: `check`, `_read`
- `tests/acceptance/b164ff38a134_fs_cli.py`: `check`, `Args`, `Args.__init__`, `run`, `run.fake_req`, `one`
- `tests/acceptance/b1b46d27fa43_webui_inspect_exposes_the_live_approval_switches_overlay_included.py`: `check`
- `tests/acceptance/b1cefb7c5e72_selfimprove_ledger_guard.py`: `check`, `shell_denied`, `fs_denied`, `py_denied`
- `tests/acceptance/b1e8979d480a_compare_baseline.py`: `_repo`, `check`, `_summary`
- `tests/acceptance/b2046555e216_unknown_arg_samples.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/b207f883bcf4_a_foreign_non_evo_branch_merges_by_full_name_under_the_same_gates.py`: `check`, `_git`, `call`
- `tests/acceptance/b21ac8976860_cycle_regularizers.py`: `check`, `propose_fake`, `propose_fake._fake`, `runner`, `runner._run`
- `tests/acceptance/b2282cb2311e_forge_behaviour_proof.py`: `check`, `proof_of_current_bytes`, `swap_steps`, `drop_args`, `keep_going`
- `tests/acceptance/b23c45d67e89_auto_sched_compaction_cache.py`: `check`
- `tests/acceptance/b25723e67927_readback_runs_the_check.py`: `check`, `mkws`, `_exec`, `_counting`
- `tests/acceptance/b2685b5d8794_android_skill_adb.py`: `check`
- `tests/acceptance/b271fab5edef_tools_ls_proof_unresolved.py`: `check`, `run_ls`, `base`
- `tests/acceptance/b272b765ec64_tools_ls_policy_health.py`: `check`, `run_ls`
- `tests/acceptance/b279c2c909f7_preship_gate_script_edge_fixes_from_evolve_review.py`: `check`, `_load_script`, `_git`
- `tests/acceptance/b2c07941fc30_explicit_or_pinned_model_whose_provider_is_unreachable_falls_back_to_routing.py`: `check`, `_pid`, `_fake_reachable`, `_Srv`, `_Srv.default_model`, `_Srv.load_session`
- `tests/acceptance/b2c3d4e5f6a7_battery_baseline_compare_classifies_new_and_known.py`
- `tests/acceptance/b304a6c69860_model_counterfactual.py`: `check`, `patch`, `restore`, `FakeSrv`, `FakeSrv.chat_system_prompt`, `FakeSrv.chat_tool_context`, `fake_stream`, `boom`, `fake_run`, `fake_req`, `_ns`
- `tests/acceptance/b30b1e2cf5d1_subagent_tool_scope.py`: `_read_spa`, `_spa_tmp`, `check`, `_roles_probe`, `_mode_full`, `_registry_read_failure`, `_stub_run`, `_spawn_fn`
- `tests/acceptance/b32eed8f5e9c_chat_inline_preview_plays_videos_and_the_preview_window_never_deforms_an_image.py`: `_read_spa`, `check`, `fn`
- `tests/acceptance/b3322772d33e_compaction_drops_the_stale_ctx_snapshot_so_the_rail_never_serves_the_pre_compaction_number.py`: `check`, `seed`
- `tests/acceptance/b34eb2491b9b_rail_density.py`: `_read_spa`, `_spa_tmp`, `check`, `src`
- `tests/acceptance/b37ecbf39d16_steer_aware_subagent_wait_returns_steer_pending_and_keeps_child_collectable.py`: `check`, `_push_later`, `_collect`
- `tests/acceptance/b393ef4ac309_deck_fit_and_row_menus.py`: `_read_deck`, `check`
- `tests/acceptance/b3a1cebf6de5_blocked_reason.py`: `check`
- `tests/acceptance/b3b10e50673d_ui_chrome.py`: `_read_spa`, `_spa_tmp`, `check`, `src`
- `tests/acceptance/b3c937afcd78_panel_tabs_and_agent_menu.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/b3f1a9c2d7e4_check_sh_gates_the_arch_inventory_not_only_the_badge.py`: `check`
- `tests/acceptance/b3f646797116_harness_contrast.py`: `check`, `rec`, `step`
- `tests/acceptance/b4132c3038af_git_sweep_prunes_clean_merged_worktrees_and_keeps_dirty_live_unmerged_and_main.py`: `check`, `git`, `add_wt`
- `tests/acceptance/b41777232220_tool_definition_drift_fingerprint_pin_approved_never_trusted_forever.py`: `check`, `tool`, `rec`
- `tests/acceptance/b45a709c376e_job_bridge_and_research_model.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/b4c7176b0330_team_session_tools.py`: `check`, `_mk`
- `tests/acceptance/b4d266f6a18e_changes_review.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/b4de5b63da17_memory_credit_lesson_lattice.py`: `check`, `kinds`
- `tests/acceptance/b4f7e87b027e_blind_session_image_attachment_never_degrades_silently_machine_caption_surrogate_when_a_vision_model_is_configured_else_a_visible_operator_notice_plus_a_harness_side_autodebug_entry.py`: `check`, `_read`, `_img`, `_wire`, `_Patch`, `_Patch.__init__`, `_Patch.__enter__`, `_Patch.__exit__`, `_patches`, `_text_of`
- `tests/acceptance/b5112a01d438_composer_status_strip.py`: `_read_spa`, `_spa_tmp`, `src`, `check`, `between`, `_P`, `_P.__init__`, `_P.poll`
- `tests/acceptance/b540d4fe2d38_stop_kills_naming.py`: `check`, `fake_stream`
- `tests/acceptance/b542b6dd429c_sid_traversal.py`: `check`
- `tests/acceptance/b57d4c3460f9_check_coverage.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/b58f05b89f3a_repeat_guard_receipt_lane_matrix_writes_delegations_lookups_batch.py`: `check`, `_tool`, `prog`, `batch`, `run_turn`, `run_turn.fake_stream`, `run_turn.fake_gated`, `stop_reason`, `injects`, `script_w2`, `script_w3`, `script_d2`, `script_l2`, `script_b1`, `script_b2`, `_git`
- `tests/acceptance/b593081d7a32_automation_ledger.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `check`, `read_src`, `_write_rows`
- `tests/acceptance/b5a1d1a3522e_the_watchdog_waits_long_enough_for_the_harness_own_restart_so_a_healthy_build_is_never_rolled_back.py`: `check`, `_git`, `run_wd`, `scenario`
- `tests/acceptance/b5d2e7a91c40_noop_edit_is_visible.py`: `check`
- `tests/acceptance/b60448f0e579_json_extract_props.py`: `check`, `rnd_scalar`, `rnd_key`, `rnd_value`
- `tests/acceptance/b605a083767a_declared_subjob_deps.py`: `check`, `wave_of`
- `tests/acceptance/b613de8fd5ff_job_delegation.py`: `check`, `read`
- `tests/acceptance/b61db7caf34a_chat_markdown_file_links.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/b644f2df4698_metrics_rollup_cli_verb_and_api_route_declared_and_parse_window_days_from_config.py`: `check`, `read`
- `tests/acceptance/b6f30a9d51c7_a_subjob_is_delivered_once_a_draining_retry_defers_to_boot_and_a_duplicate_claim_is_a_noop_receipt.py`: `check`, `_write_store`, `_job`, `_seed`, `_run_one`, `_retry_agent`
- `tests/acceptance/b6fb35141bc9_context_empty_state_distinguishes_no_session_selected_from_no_context_yet.py`: `check`, `_skip`, `_extract_fn`
- `tests/acceptance/b725eda48a8d_harness_trace_truthfulness.py`: `check`, `run_trace`
- `tests/acceptance/b732b76dbec9_grant_survives_rename.py`: `check`
- `tests/acceptance/b73bd69f769a_evolve_merge_preview_tolerates_a_conflict_confined_to_the_generated_arch_docs_and_regenerates_them_in_the_merge_commit.py`: `check`, `_git`, `_write`, `_mk_repo`, `_branch`, `_regen`, `_env`, `_head`, `_clean`, `_merge_head`, `_show`, `_branch_pin`, `_branch_clash`, `_paths_for`
- `tests/acceptance/b73e24d88657_stt_language.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/b73f9bb170c1_history_replay_never_kills_live_worked_for_timer.py`: `check`
- `tests/acceptance/b77145b178ea_reversibility_gain_history.py`: `check`, `kinds`
- `tests/acceptance/b78da43a57f9_readback_chain_anchor_ignores_internal_rows.py`: `check`, `_live_msgs`, `_state`, `_write`
- `tests/acceptance/b78e9bf9c5ac_the_git_unmerged_and_worktree_attention_lines_wrap_their_names_instead_of_cutting_them_with_an_ellipsis.py`: `check`, `rule`
- `tests/acceptance/b7c2e5a91f44_git_graph_wrap_one_line_toggle.py`: `check`, `read`, `_strip_js`, `fn`
- `tests/acceptance/b7ddb66a403c_awareness_diagnostics_orchcredit.py`: `check`, `close`, `kinds`
- `tests/acceptance/b7e10be3ad59_preship_gate_script_runs_the_configured_steps_and_writes_structured_evidence.py`: `check`, `sh`
- `tests/acceptance/b7e2c4d19a63_autodebug_janitor_round_carries_no_per_round_entry_cap.py`: `check`
- `tests/acceptance/b7eac51b8f91_harness_ablation.py`: `check`, `sample`
- `tests/acceptance/b818b629a114_a_delegated_external_harness_turn_records_a_metrics_ledger_row_and_an_agent_external_turn_event.py`: `check`
- `tests/acceptance/b820991e2a84_jag462_sweep.py`: `_read_spa`, `_spa_tmp`, `check`, `_read`, `_FakeSess`, `_FakeSess.__init__`
- `tests/acceptance/b858bc06742c_restart_resumed_turn_killed_before_first_persisted_step_is_resumed_again_not_silently_skipped_and_zero_progress_retries_end_loudly.py`: `check`, `_open_journal`, `_closed_journal`, `_no_journal`, `_reset`, `_recover`, `_wait_cont`
- `tests/acceptance/b85bcdafe666_bestofn_selfevolve.py`: `check`, `_status`
- `tests/acceptance/b87bdeec3d2b_subagent_chat_nesting.py`: `_read_spa`, `_spa_tmp`, `check`, `fake_child`, `parent_emit`
- `tests/acceptance/b8858df9e109_run_cost_ui.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/b8bc4434fe6c_every_non_operator_user_injection_names_its_sender_in_content_and_an_operator_turn_is_stamped_operator.py`: `check`, `_names`, `_attributed`, `_g`, `_meta`, `_wait_user`, `_post`
- `tests/acceptance/b8c911a16f62_a_telegram_voice_toggle_sends_each_answer_as_a_spoken_voice_note_through_sendvoice.py`: `check`
- `tests/acceptance/b8c917a6eb93_ui_icon_and_status_bars.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/b8cbc700577c_resilience.py`: `check`, `_cfg`, `_cfg._f`, `_mk`
- `tests/acceptance/b8d615226273_permissions_split.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/b8d97070114d_chat_taint.py`: `check`, `_mode`, `_restore`, `_fake_execute`
- `tests/acceptance/b8e4c91a2f07_remains_pill_solid_fill_and_partial_turn_verify_save.py`: `check`, `read`
- `tests/acceptance/b935d6ac529a_harness_chat_diagnostics.py`: `ChatDiagnostics`, `ChatDiagnostics.test_persisted_tool_error_fallback`, `ChatDiagnostics.test_persisted_tool_error_fallback.provider`, `OfflineHermeticity`, `OfflineHermeticity.test_offline_skips_a_network_client`, `OfflineHermeticity.test_offline_skips_a_network_client.boom`, `OfflineHermeticity.test_offline_still_allows_a_stdio_client`
- `tests/acceptance/b966ea4a338e_floating_jobs_window_drags_fully_free_with_only_a_grab_strip_kept_in_view.py`: `check`
- `tests/acceptance/b973c5e3d4ca_state_writes_are_atomic.py`: `check`, `_patch`, `_patch.rec`, `_patch.restore`, `_boom`
- `tests/acceptance/b97d448e3807_harness_admission.py`: `experiment`, `verified_group`, `verified_report`, `Admission`, `Admission.setUp`, `Admission.test_unverified_cycle_never_writes_an_inbox_entry`, `Admission.test_unverified_successor_never_writes_an_inbox_entry`, `Admission.test_snapshot_mismatch_never_writes_an_inbox_entry`, `Admission.test_reference_from_another_package_never_writes_an_inbox_entry`, `Admission.test_unchanged_package_is_not_an_experiment`, `Admission.test_skill_only_experiment_has_nothing_approvable`, `Admission.test_verified_experiment_admits_one_pending_proposal_with_evidence`, `Admission.test_verified_experiment_admits_one_pending_proposal_with_evidence.capture`, `Admission.test_approval_refuses_harness_without_bound_evidence`, `Admission.test_approval_refuses_incomplete_run_evidence`, `Admission.test_approval_refuses_runs_of_one_unchanged_package`, `Admission.test_approval_refuses_an_unbound_snapshot_digest`, `Admission.test_approval_applies_a_fully_verified_experiment`, `Admission.test_denial_still_works_without_evidence`
- `tests/acceptance/b984597b2f26_finish_request_verification.py`: `check`
- `tests/acceptance/b995175fd272_the_agent_plugins_forge_group_reaches_the_progressive_discovery_plan_and_prices_exposure_against_a_token_budget.py`: `check`
- `tests/acceptance/b9977c82c683_auto_compaction_trigger_is_checked_before_every_model_call_not_only_when_the_tool_budget_runs_out.py`: `check`, `fake_compact`, `recording_stream`, `recording_stream._call`, `run_turn`, `_used_rule`
- `tests/acceptance/ba3888012229_unknown_outcome.py`: `check`
- `tests/acceptance/ba49904b6d64_sessions_peek_and_lifecycle_ride_natively_so_the_peek_surface_is_reachable_on_the_native_lane.py`: `check`, `_read`
- `tests/acceptance/ba4f6f9cad9b_a_restart_parked_goal_turn_never_pauses_the_goal_and_never_starts_a_new_turn.py`: `check`
- `tests/acceptance/ba60273a767d_model_retry_budget.py`: `check`, `_http_error`, `_Resp`, `_Resp.__enter__`, `_Resp.__exit__`, `_run_seq`, `_run_seq.fake`
- `tests/acceptance/ba9ace6992b5_telegram_git.py`: `check`, `call`
- `tests/acceptance/ba9f1323a6e8_git_multi_ref_compare_and_the_reviewer_over_a_comparison_in_the_tool_and_the_source_panel.py`: `_read_spa`, `check`, `sh`, `write`, `_stub`
- `tests/acceptance/baf760b941b2_evidence_stress_paired.py`: `check`, `kinds`
- `tests/acceptance/baf8c8485dcc_mobile_source_control_readable.py`: `_read_spa`, `_spa_tmp`, `check`, `block`, `media_body`
- `tests/acceptance/bafb852b3cdd_static_prompt_text_lives_in_agent_prompts_module_re_exported_by_agent_agent.py`: `check`
- `tests/acceptance/bb0f74fe5a04_graph3d_deck_route_serves_own_tab.py`: `check`, `get`
- `tests/acceptance/bb3af3f6db8f_no_progress_with_open_todos_faces_the_verifier.py`: `check`, `_sess_with`
- `tests/acceptance/bb3bf20f7bd3_registry_catalog.py`: `check`, `flaky`
- `tests/acceptance/bb3c440cabf6_todo_owner_truth.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/bb4dc8e734c5_tool_policy_coverage_ui.py`: `_read_spa`, `_spa_tmp`, `check`, `block`
- `tests/acceptance/bb6b46322604_deck_feed_and_fullheight.py`: `_read_deck`, `_read`, `check`
- `tests/acceptance/bb82b1d97aad_data_home_outside_repo.py`: `check`, `inside`
- `tests/acceptance/bba0f231393d_todo_superseded.py`: `_read_spa`, `_spa_tmp`, `check`, `_graph`
- `tests/acceptance/bba1e0232a55_spec_a_core_skills_debug_class_fix_report_to_user_strategic_vision_autodebug_categories.py`: `check`, `read`, `entry`
- `tests/acceptance/bbb0583639df_settings_models_stage_generated_routing_providers_collapsible_reviewer_muse_ember.py`: `check`, `_read`, `_role_models`
- `tests/acceptance/bbb60525ec48_job_kinds_separated.py`: `_read_deck`, `check`, `_read`
- `tests/acceptance/bbd56a895e0d_a_live_scripted_turn_re_issuing_an_identical_successful_call_is_blocked_and_steered_keeping_the_turn_alive_until_the_blocked_cap_and_the_steer_recovers_the_goal.py`: `check`, `run_turn`, `run_turn.fake_stream`, `run_turn.fake_gated`, `steers`, `stop_reason`, `iterations`, `script_switch`
- `tests/acceptance/bbe2a3f4e1bf_plan_base_one.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/bbf0b9e4ed0b_run_bound_approval.py`: `_repo`, `check`, `_approve`
- `tests/acceptance/bc130fb8d932_threads_chapters.py`: `_read_spa`, `_spa_tmp`, `check`, `_read`
- `tests/acceptance/bc18e85bed0e_read_own_transcript.py`: `check`
- `tests/acceptance/bc4304726264_the_served_stylesheet_carries_a_build_query_so_a_merged_css_change_reaches_the_tab.py`: `check`
- `tests/acceptance/bc65cbc7ebf1_git_graph_commit_click_must_not_move_the_view_no_scrollintoview_in_the_panel_render_anchor_path_scroll_position_preserved_across_repaint.py`: `check`
- `tests/acceptance/bc9e689fbeb7_skill_bundle_metadata_and_scripts_layout.py`: `_repo`, `check`
- `tests/acceptance/bcfc18a5e89a_jobs_deps_cli.py`: `check`, `Args`, `Args.__init__`, `run`, `run.fake_req`, `one`, `_args`
- `tests/acceptance/bd12e2fb9f2b_gitevolve_skill_states_gitignored_paths_cannot_be_delivered_via_evolve_worktree.py`: `check`
- `tests/acceptance/bd40e9a7e1cb_harness_text_no_second_truth.py`: `check`, `_with_graph`
- `tests/acceptance/bd7a4d98569d_session_delete_final.py`: `check`, `spath`, `delete_like_handler`
- `tests/acceptance/bd8a40b36a8c_harness_candidate_ownership.py`: `CandidateOwnership`, `CandidateOwnership.setUp`, `CandidateOwnership.test_editor_candidate_generation_does_not_write_approval_inbox`, `CandidateOwnership.test_valid_empty_candidate_array_is_a_clean_no_edit_decision`, `CandidateOwnership.test_standalone_script_has_no_consumer_and_is_refused`, `CandidateOwnership.test_guardrail_is_loaded_through_existing_rules_owner`, `CandidateOwnership.test_probe_plan_pins_model_and_boxes_all_rule_state`, `CandidateOwnership.test_legacy_harness_proposal_cannot_bypass_missing_experiment_gate`
- `tests/acceptance/bd9e22388aa4_job_create_explicit_workers.py`: `check`, `_create`, `_agents`
- `tests/acceptance/bdcb5107a891_a_reloaded_subagent_card_binds_from_its_persisted_string_args_and_reveals_its_nested_trace_in_one_click.py`: `check`, `_read`, `_node_proof`
- `tests/acceptance/bdeb903f735c_job_work_product.py`: `_read_deck`, `check`, `_graph`, `_node`, `_method_body`
- `tests/acceptance/be0eb8c2036e_model_blank_failover.py`: `check`, `stub_stream`, `run`, `_cap_publish`, `_fails`, `_fallback`, `_HTTPErr`, `_BodyErr`, `_BodyErr.read`
- `tests/acceptance/be2bcd808b44_prompt_trim_sections_pinned_phrases_and_dedup.py`: `check`, `_read`
- `tests/acceptance/be319406b3c6_finish_summary_quoting_a_call.py`: `check`
- `tests/acceptance/be3ff15206f2_scm_commit_actions.py`: `check`, `git`
- `tests/acceptance/be5df4667e78_telegram_web_tool_rows_show_the_webui_hit_list_and_the_answer_carries_the_sources_fold.py`: `check`, `Rec`, `Rec.__init__`, `Rec.send_message`, `Rec.edit_message_text`, `Rec.delete_message`, `Rec.send_chat_action`
- `tests/acceptance/bea3a9b7990b_failure_window.py`: `check`, `session`, `record`
- `tests/acceptance/bec1f2b8525e_tool_effects_catalog.py`: `check`
- `tests/acceptance/bf589de78367_spec_d_verifier_failure_report_carries_expected_observed_location_and_next_step.py`: `check`
- `tests/acceptance/bf632aa5fb66_register_no_double_count.py`: `check`, `card`, `session`, `record`, `cls`
- `tests/acceptance/bf848a759b26_repair_status_stamp.py`: `check`, `md`
- `tests/acceptance/bf894fd87414_subagent_child_output_collapse_toggles.py`: `check`, `fn_body`
- `tests/acceptance/bfb56dfeabd7_agent_diagnostics_models.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/bfe5969e2699_a_chat_model_pick_sets_only_that_chat_and_never_rewrites_the_global_default_fallback_for_other_chats.py`: `check`, `read`, `fn_body`
- `tests/acceptance/bff29f9e07a8_evolve_commit_takes_a_per_worktree_writer_lock_and_refuses_a_second_writer_with_a_named_message_instead_of_the_raw_git_index_lock_error.py`: `check`, `_git`, `_poke`, `_hold_and_call`, `_hold_and_call._holder`, `_probe`, `_valid_or_missing`, `_real_probe`, `_fake_git`
- `tests/acceptance/c00f8041fc52_theme_shell.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/c042f3a24c69_fanout_hint_for_an_exclusive_tools_session_names_a_batch_of_direct_tool_calls_not_subagents.py`: `check`
- `tests/acceptance/c069e86abf30_approval_card_states_each_fact_once_and_a_deny_only_add_cannot_relieve_friction.py`: `check`, `_log_rows`, `_proposals`, `_logged_reason`
- `tests/acceptance/c0b8ad0bf8eb_rule_placement_policy.py`: `check`
- `tests/acceptance/c100be95ca06_system_prompt_chip_is_latest_only_live_like_the_persisted_record_and_the_rewind_control_reserves_the_turn_summary_corner.py`: `check`, `_read`
- `tests/acceptance/c10ee7a197db_scroll_preserve_and_shared_model_picker_graphics.py`: `check`, `_read`
- `tests/acceptance/c14a9cd9c896_job_ops.py`: `_read_deck`, `check`
- `tests/acceptance/c1c3c8608a91_an_expanded_commit_keeps_the_source_graph_lanes_continuous_through_its_file_list.py`: `check`
- `tests/acceptance/c20ef6c7c17a_self_info_identity.py`: `check`
- `tests/acceptance/c21eca12660b_state_review_uncertainty.py`: `check`, `close`, `kinds`
- `tests/acceptance/c24e39182629_draft_synth_owner.py`: `check`
- `tests/acceptance/c26205a074db_english_only_codebase.py`: `check`, `italian_prose`, `scan`, `main`
- `tests/acceptance/c28bc6cd5294_a_settings_save_is_live_on_the_next_turn_hot_reload_of_every_section_and_provider.py`: `check`, `_src`, `_seed`, `_clean`
- `tests/acceptance/c29df57eb4d4_stt_worker_env.py`: `check`
- `tests/acceptance/c2f9974e3b30_harness_library.py`: `check`
- `tests/acceptance/c34d56e78f90_auto_sched_acp_a2a.py`: `check`
- `tests/acceptance/c37a99be359e_shell_heredoc_hint.py`: `check`
- `tests/acceptance/c3aae4be8014_narration_sentence_precedes_the_tool_json_in_the_chat_protocol_prompt.py`: `check`
- `tests/acceptance/c3c9647c4a4d_agent_loop_history.py`: `check`
- `tests/acceptance/c3d4e5f6a7b8_repeat_guard_sets_cover_observed_loop_tools.py`
- `tests/acceptance/c41a9e07b3d5_arch_staleness_and_prompt_orienting.py`: `check`
- `tests/acceptance/c41e7b2a9d30_a_no_progress_subagent_verdict_names_the_dirty_worktree_state.py`: `check`, `_git_tree`
- `tests/acceptance/c4906caa7a30_git_log_route_deadline_bounds_the_worktree_wip_extras_and_diagnostics_serves_last_good_immediately.py`: `check`, `_boom`, `_wip`, `_wc`, `_slow_collect`
- `tests/acceptance/c4a0d41c9be5_invalid_action_names_the_tool.py`: `check`
- `tests/acceptance/c4a7e91b3d02_mobile_four_defects_remains_icon_logo_hidden_tabbar_every_page_clear_repaints_transcript.py`: `check`, `read`, `_strip_js`, `fn`, `node`, `_block`
- `tests/acceptance/c4a91e2b7d05_subagent_step_cap_matches_its_fallback.py`: `check`
- `tests/acceptance/c4a9f21e7b83_402_affordable_metrics.py`: `check`, `_req`, `_402`, `fake_urlopen`, `always402`, `no_afford`
- `tests/acceptance/c4b1d90e7a52_skill_chip_glyph_follows_the_name.py`: `_read`, `_block`, `check`, `svg`
- `tests/acceptance/c4d1e8a9b2f3_bgjobs_post_restart_durable_log_fallback.py`
- `tests/acceptance/c4d26e6d8dea_repair_lifecycle.py`: `check`, `session`
- `tests/acceptance/c4da2b318a5b_harness_skill_admission.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/c4f39df00cea_openai_tools_emits_wire_unique_names_and_duplicate_tool_names_classify_fatal.py`: `check`, `fake_catalog`
- `tests/acceptance/c50e6b836f8b_the_default_agents_md_states_parallel_work_uses_one_worktree_per_unit_of_work.py`: `check`
- `tests/acceptance/c52473e35e90_web_payload.py`: `check`, `_hit`, `_fake`, `_dead`
- `tests/acceptance/c52cc87ed26e_self_evolution_loop.py`: `check`, `digest`, `overlay_data`, `proposals_on_disk`
- `tests/acceptance/c53be88e03e4_self_route_carries_failures.py`: `check`, `_fake`
- `tests/acceptance/c564ae8c3327_tb_openclaw_arm.py`: `check`, `_Boom`, `_Boom.__init__`, `_Sess`
- `tests/acceptance/c587f34ed661_delegation_authority_chain.py`: `check`
- `tests/acceptance/c593685f09fd_turn_effort.py`: `check`, `_boom`, `_boom_gaps`
- `tests/acceptance/c5947239b215_harness_coverage.py`: `_read_spa`, `_spa_tmp`, `check`, `_cell`, `_good_system`, `read`
- `tests/acceptance/c5da04c31a01_harness_actions_are_discoverable_and_their_payload_is_taught_todo_update_steps_and_webui_reload_is_a_registry_tool.py`: `check`
- `tests/acceptance/c5f1d6172069_harness_probe_safety.py`: `ProbeSafety`, `ProbeSafety.setUp`, `ProbeSafety.test_default_runner_refuses_before_copy_or_host_spawn`, `ProbeSafety.test_direct_default_spawn_has_no_host_execution_path`, `ProbeSafety.test_nested_copy_refuses_before_creating_destination`, `ProbeSafety.test_failed_injected_runs_leave_no_scratch_tree`, `ProbeSafety.test_failed_injected_runs_leave_no_scratch_tree.explode`, `ProbeSafety.test_returned_goal_is_not_rewritten_to_force_match`, `ProbeSafety.test_preparation_failure_cleans_scratch_without_calling_runner`, `ProbeSafety.test_existing_probe_id_cannot_overwrite_or_delete_prior_scratch`
- `tests/acceptance/c60bbad9bd84_shell_cwd.py`: `_read_spa`, `_spa_tmp`, `check`, `wsdir`, `_fake_run`, `_dec`
- `tests/acceptance/c65798fe57f5_git_ai_review_passes_delete_one_pass_and_clear_failed_passes_from_the_persisted_analysis.py`: `check`
- `tests/acceptance/c66b7383d83a_fork_replay_record.py`: `check`, `mk`
- `tests/acceptance/c6757b13e802_readback_reads_text.py`: `check`, `_write`, `_Fixture`, `_Fixture.do_GET`, `_Fixture.log_message`, `_ToFixture`, `_ToFixture.open`
- `tests/acceptance/c67bd8b50564_wire_genai_semconv_into_runtrace_additively_fail_open.py`: `check`, `test_semconv_method_maps_kind_and_model`, `test_tool_kind_maps_to_execute_tool`, `test_get_run_trace_exposes_genai_without_losing_keys`
- `tests/acceptance/c67f811f4858_the_resume_gate_decides_from_the_run_lifecycle_a_turn_closed_by_run_end_and_chat_stream_end_without_chat_done_is_never_resumed_as_a_phantom_run_and_the_resume_never_reuses_a_finished_turn_started_ts.py`: `check`, `_reset`, `_sess`, `_journal`, `_listener`
- `tests/acceptance/c682f1173fb9_tools_overlay_survives_wipe_via_bak_and_mirror_stale_render_never_writes_defaults.py`: `check`
- `tests/acceptance/c686a8cdf7b6_stop_kills_work.py`: `check`, `_job`, `_cmd`
- `tests/acceptance/c6ccdf53124a_knowledge_compact_rows.py`: `_read_spa`, `_spa_tmp`, `check`, `_fn`
- `tests/acceptance/c6cfd4eec9f5_a_dirty_integration_checkout_makes_merge_refuse_with_dirty_populated_and_no_merge_process_attempted.py`: `check`, `git`
- `tests/acceptance/c6de081f7104_closeout_verification.py`: `check`, `_cfg`, `_restore`, `_fresh`, `_green`, `_red`, `_run`, `_close`
- `tests/acceptance/c71289ed51dd_fs_read_reads_a_newline_free_file_by_byte_offset_so_an_offloaded_one_line_payload_can_be_recovered.py`: `check`, `_write`
- `tests/acceptance/c71a0d4be9f2_pending_proposal_backlog_carries_age_staleness_and_a_wake_up.py`: `check`
- `tests/acceptance/c71d139d0ee8_a_batched_subagent_item_recalls_an_existing_child_and_keeps_its_thread.py`: `check`, `Fake`, `Fake.__init__`, `Fake.spawn`, `Fake.resume`, `Fake.collect`
- `tests/acceptance/c73f82ff5b57_ui_edit_parity.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `check`, `FakeHandler`, `FakeHandler.__init__`, `FakeHandler._send`, `call`, `mk`, `_spawn`
- `tests/acceptance/c7674945ed42_cascade_delete.py`: `check`
- `tests/acceptance/c7688098966c_severity_gate_trivial_diffs_skip_the_ai_review_and_severe_diffs_classify_up.py`: `check`, `_git`, `_write`, `_mk_repo`, `_std`
- `tests/acceptance/c76fb7dc3c1c_worker_outcome.py`: `check`, `_always_blocked`, `_one_done`, `_provider_error`
- `tests/acceptance/c7754bb02f82_live_ui.py`: `_read_spa`, `_spa_tmp`, `_read`, `check`, `_fn`
- `tests/acceptance/c7ad83796ee2_subagent_default_cfg_parity_with_shipped_subagents_yaml.py`: `check`, `norm`, `shipped_file`
- `tests/acceptance/c7d4e8a1b902_graph_dense_third_mode_and_frameless_toggle.py`: `check`, `read`, `_strip_js`, `fn`
- `tests/acceptance/c809faed0d77_memory_kinds.py`: `check`
- `tests/acceptance/c8297622b23d_output_budget.py`: `check`, `read`
- `tests/acceptance/c83220692a03_repos_and_sections.py`: `_read_spa`, `_spa_tmp`, `check`, `sh`, `mkrepo`
- `tests/acceptance/c86993ebed71_post_merge_restart_diagnose_obligation_is_recorded_surfaced_as_service_stale_and_cleared_only_after_restart.py`: `check`
- `tests/acceptance/c899ba2aa284_guard_block_messages_name_the_exact_sanctioned_evolve_tool_for_worktree_remove_and_branch_delete.py`: `check`, `decide`, `tool`
- `tests/acceptance/c8a1f6d0e3b7_commit_and_actor_chips_name_the_agent_code_not_the_session_id.py`: `check`
- `tests/acceptance/c8a3f8dd8080_job_delegation_subjobs.py`: `check`, `_fake_stream`
- `tests/acceptance/c9111a3a4eeb_cd_into_the_shared_checkout_then_stash_is_blocked.py`: `check`, `git`, `run_guard`
- `tests/acceptance/c958a600db99_job_dispatch_race.py`: `check`, `make_job`, `slow_get`, `slow_update`
- `tests/acceptance/c98438427f19_every_tracked_config_has_a_sanitized_example_counterpart_with_same_top_level_keys.py`: `check`, `tracked_configs`, `top_keys`
- `tests/acceptance/c99e37ed4907_miner_junk_filter.py`: `check`
- `tests/acceptance/c9acf15a5b30_trace_store_shell_deny.py`: `check`, `decision`
- `tests/acceptance/c9bf24e92b0f_workspace_folder_gate.py`: `_read_spa`, `_spa_tmp`, `check`, `_function_body`
- `tests/acceptance/c9d9a0e8cb92_the_context_meter_coalesces_identical_concurrent_requests_instead_of_recomputing_the_transcript_eight_times.py`: `check`, `fake_usage`, `worker`
- `tests/acceptance/c9e9d08b20a8_argkv_tool_dialect.py`: `check`
- `tests/acceptance/ca077df34fa0_the_converging_lane_at_a_merge_keeps_the_hue_it_had_above_not_the_reborn_column_s.py`: `check`
- `tests/acceptance/ca0dfc569d8d_registry_adoption.py`: `check`, `digest`, `overlay_data`
- `tests/acceptance/ca13203ae797_source_control_analysis_lifecycle_review_and_comparison_persist_across_a_reload_and_only_an_explicit_close_clears_them.py`: `_read_spa`, `check`, `_fn`
- `tests/acceptance/ca1b708becd3_research_citations.py`: `check`
- `tests/acceptance/ca44ce39d4ed_deliverable_readback.py`: `check`, `_gate`
- `tests/acceptance/ca5112a97753_autodebug_registration_never_downgrades_occurrences_sanitizes_interpolated_values_and_skips_zero_read_loop_counts.py`: `check`, `_read`, `_entries`, `_occ`
- `tests/acceptance/ca5778cbec9d_a_unique_tail_diff_path_still_resolves_when_no_exact_journal_entry_exists.py`: `check`
- `tests/acceptance/ca7998274320_cache_and_cleanup.py`: `check`
- `tests/acceptance/caa99cefec52_settings_density.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/cb0a20763356_successful_repeat_with_volatile_observation_or_in_batch_lane_is_blocked_and_steered_early.py`: `check`, `_call`, `run_turn`, `run_turn.fake_stream`, `run_turn.fake_gated`, `steers`, `stop_reason`, `_volatile`, `script_c`, `_poll`, `script_d`
- `tests/acceptance/cb66a1e39adc_a_routine_fire_re_admits_its_own_session_id_so_a_tombstoned_routine_r_does_not_orphan_a_new_session.py`: `check`, `_FakeReg`, `_FakeReg.resolve`, `_boom`
- `tests/acceptance/cb90b1a63502_chat_dead_file_links_are_plain_text_and_in_workspace_absolute_paths_resolve_to_editor_links.py`: `check`, `_read`, `grab`, `grab_const`
- `tests/acceptance/cb991b0250b9_raw_tool_call_json_envelopes_never_persist_as_model_facing_assistant_history_nor_un_normalised_actions.py`: `check`
- `tests/acceptance/cb9b87850e67_job_rows.py`: `_read_deck`, `check`
- `tests/acceptance/cba50bfb1ecb_a_resumed_turn_cumulative_elapsed_time_is_continuous_across_a_restart_and_never_reads_0_0_while_steps_are_counted.py`: `check`
- `tests/acceptance/cbe9dec2fea2_data_and_backup_panel_first_in_settings_whole_data_folder_snapshot_shown_complete_diagnostics_test_the_backup.py`: `_read_spa`, `check`
- `tests/acceptance/cc27c2261779_live_job_coordinator_and_unattended.py`: `check`, `_fake_stream`
- `tests/acceptance/cc2d2718427c_describe_budget_and_failure_case_export_from_scheduled_harness_sweep.py`: `check`
- `tests/acceptance/cc2decbb0976_subagent_done_frame_carries_the_verdict_error_not_the_raw_run_status.py`: `check`, `_stub_new_run`, `_probe`
- `tests/acceptance/cc40c404a6c7_restart_survival_re_arms_a_running_job_and_resumes_a_checkpointed_turn.py`: `check`, `_record_dispatch`
- `tests/acceptance/cc42a5b00e4f_audit_toolspace_fastpath.py`: `check`, `close`, `kinds`
- `tests/acceptance/cc7298611b4f_token_on_cmdline_diag.py`: `check`
- `tests/acceptance/cca414b88d26_the_speculation_budget_checker_measures_observation_stall_slack_sizes_the_out_of_order_window_and_judges_the_commit_frontier_for_false_accepts.py`: `check`, `near`
- `tests/acceptance/ccc7b4cd2475_doing_turn_end.py`: `check`, `_nodes`
- `tests/acceptance/ccd1bdfef2a1_the_graph_names_every_ref_with_an_overflow_chip_marks_remote_refs_and_can_hide_a_ref_or_filter_rows.py`: `check`, `_read`
- `tests/acceptance/ccd8dfb9da2f_transcript_log_and_thought_frame.py`: `_read_spa`, `_spa_tmp`, `check`, `block`
- `tests/acceptance/ccde23197649_autoidx_visibility.py`: `_read_spa`, `_spa_tmp`, `check`, `events_of`
- `tests/acceptance/ccf76abd0ded_improve_evolve_gate.py`: `_repo`, `check`
- `tests/acceptance/ccfcd32b2bdd_self_tools_echoes_ignored_args_and_lists_harness_actions.py`: `main`
- `tests/acceptance/cd0b693746c1_a_shell_command_that_is_a_bare_action_json_object_is_refused_by_name_never_run_through_bash.py`: `check`, `stub_ok`, `stub_ok._stub`
- `tests/acceptance/cd1de2c47850_read_boundary_instructions_conflicts.py`: `check`, `flaky`, `reader_after_rebuild`
- `tests/acceptance/cd260f20f530_subagent_trace_loader_is_added_even_when_a_thought_row_is_present.py`: `check`, `_read`
- `tests/acceptance/cd32ba9b183f_stt_send_race_behaviour.py`: `_read_spa`, `_spa_tmp`, `check`, `body_of`, `main`
- `tests/acceptance/cd5d234fda6d_compaction_cap_and_fanout.py`: `check`
- `tests/acceptance/cd8641b6a140_context_compact.py`: `_read_spa`, `_spa_tmp`, `check`, `src`, `block`
- `tests/acceptance/cdba97de0527_guardrail_stage_values_before_before_tool_after_on_governance_decide.py`: `check`
- `tests/acceptance/ce12b2878953_prompt_security.py`: `_repo`, `check`
- `tests/acceptance/ce2f3562e632_a_provider_403_key_limit_keeps_its_body_and_is_classified_as_quota_exhausted.py`: `check`
- `tests/acceptance/ce7b71ad436b_the_prompt_side_tool_card_must_match_the_validator_schema_for_every_tool.py`: `_fail`, `main`
- `tests/acceptance/ce80312b5111_compaction_brief_late_constraint.py`: `check`
- `tests/acceptance/ce9fe6c6b35f_priority_values_crossenv.py`: `check`, `kinds`
- `tests/acceptance/cedda84bece7_nucleous_option_targets.py`: `check`, `denied`, `allowed`
- `tests/acceptance/cef6d667e9a4_handoff_receipts.py`: `_repo`, `check`, `_FakeSrv`, `_FakeSrv.__init__`, `_FakeSrv.get_or_create_session`, `_FakeSrv.persist_inject`
- `tests/acceptance/cef6eac277ec_git_live_tombstones_stale_save_cannot_resurrect_deleted_review_runs.py`: `check`, `blob`, `whens`
- `tests/acceptance/cf135d8c706e_clean_stream_and_rules_folder.py`: `_read_spa`, `_spa_tmp`, `src`, `check`, `between`
- `tests/acceptance/cf2025b11c29_meta_tools_truth.py`: `check`
- `tests/acceptance/cf2d38a350c5_the_subagent_answer_sits_right_after_the_brief_above_the_activity_rail_and_is_never_born_folded.py`: `check`, `_read_spa`, `_order_proof`
- `tests/acceptance/cf4fb4e63dc2_the_daily_money_cap_stops_an_interactive_chat_turn_the_same_way_it_stops_a_run_or_a_job.py`: `check`, `_cfg`, `_restore`, `_seed`, `_read`
- `tests/acceptance/cf850a59a68d_folding_invocation_evolution.py`: `check`, `kinds`
- `tests/acceptance/cf8c35014a44_autodebug_write_coerces_an_out_of_enum_failure_mode_and_the_strict_finding_prints_the_members.py`: `check`
- `tests/acceptance/cf924a25168d_model_cost_lock.py`: `check`, `_locked`, `_stub`
- `tests/acceptance/cfa8c9aa04db_a_malformed_job_plan_topology_is_validated_and_refused_before_scheduling.py`: `check`, `_read`
- `tests/acceptance/cfc3b43c176d_register_panel.py`: `_read_spa`, `_spa_tmp`, `check`, `session`, `fail`, `okc`
- `tests/acceptance/cff4ad764cb2_generate_surfaces.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/d0118f9314e8_json_artifact.py`: `check`, `read`
- `tests/acceptance/d0362808ddb2_self_reset_and_line.py`: `check`, `_mk`, `_recorder`
- `tests/acceptance/d03cdd488101_fs_write_deny.py`: `check`
- `tests/acceptance/d04fdc12f6d3_paperclip_rest_bridge.py`: `check`, `FakeResponse`, `FakeResponse.__init__`, `FakeResponse.read1`, `FakeResponse.read`, `FakeResponse.close`, `FakeOpener`, `FakeOpener.__init__`, `FakeOpener.__call__`, `_invocation`, `_client`
- `tests/acceptance/d07683b030a8_optimizer_memory_detour_patch.py`: `check`, `kinds`, `mem_for`
- `tests/acceptance/d093011acec5_a_varying_max_bytes_fs_read_loop_on_one_path_is_blocked_pre_dispatch_and_unrelated_progress_does_not_reset_the_blocked_chain_but_an_edit_to_the_path_re_allows_reads.py`: `check`, `read_call`, `shell_call`, `batch_read_call`, `run_turn`, `run_turn.fake_stream`, `run_turn.fake_gated`, `steers`, `stop_reason`, `reads`, `script_b`, `script_c`, `script_d`, `script_f`, `script_g`
- `tests/acceptance/d0cc67261507_kb_external_sources.py`: `_read_spa`, `_spa_tmp`, `check`, `_Resp`, `_Resp.__init__`, `_Resp.read`, `_Resp.geturl`, `_Resp.__enter__`, `_Resp.__exit__`, `_fake_extract`, `_boom`, `_fake_orphan_extract`
- `tests/acceptance/d0ce4cc3e66f_plugin_activation.py`: `check`, `write`, `pkg`, `FakeSession`, `FakeSession.__init__`, `FakeSession.connected`, `FakeSession._connect_stdio`, `FakeSession.initialize`, `FakeSession.fetch_tools`, `FakeSession.call_tool`, `FakeSession.close`, `reset`, `members_of`, `member`
- `tests/acceptance/d0de33d173b4_the_two_self_improvement_ledgers_are_bounded_the_attribution_ledger_by_last_use_the_optimizer_log_by_newest_rows_never_below_the_shipped_fallback.py`: `check`, `_ledger`
- `tests/acceptance/d1224209de3e_log_with_a_grep_pattern_naming_the_commit_words_is_allowed.py`: `check`, `git`, `run_guard`
- `tests/acceptance/d12f6353b547_watchdog_write_lock.py`: `check`, `_deny`
- `tests/acceptance/d18e02fe349e_detached_dispatch.py`: `check`, `read`
- `tests/acceptance/d193675a6cba_a_session_exposes_its_lifecycle_goal_verdict_todo_counts_and_correct_end_identifier_to_another_session_without_reading_the_transcript.py`: `check`
- `tests/acceptance/d194cda6507b_evolve_merge_refuses_a_branch_with_zero_commits_ahead_whose_worktree_is_dirty_with_untracked_work_and_still_accepts_a_clean_zero_ahead_branch.py`: `check`, `git`
- `tests/acceptance/d1ba8801b04b_ledger_hash_chain.py`: `check`, `digest`, `rows`, `rewrite`, `code`, `fresh`
- `tests/acceptance/d1ec75a9d611_rules_audit_templated_paths.py`: `check`, `_patched`
- `tests/acceptance/d21b237a5795_after_a_webui_change_the_agent_calls_the_reload_tool_instead_of_leaving_a_click_to_reload_chip.py`: `check`, `read`
- `tests/acceptance/d2531058a9fc_settings_ui_round.py`: `_read_spa`, `_spa_tmp`, `check`, `_fn`
- `tests/acceptance/d262c52c3f2e_compaction_cheap_tier_dedup_canonicalize_prefix_guard.py`: `test_dedup_keeps_newest`, `test_canonicalize_json_and_logs`, `test_prefix_guard`
- `tests/acceptance/d269589fea2c_a_root_pytest_collect_only_reports_no_errors.py`: `check`, `_collect_only`, `main`
- `tests/acceptance/d28ea72b2601_remains_loop_heading_empty_word_resumed_gate_placeholder_send.py`: `check`, `_drive_resumed`
- `tests/acceptance/d2a6c9a5cacc_brand_menu_and_changelog.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/d2c9ae1948e9_untitled_autoname.py`: `_read_spa`, `_spa_tmp`, `check`, `_read`, `_grow`, `_stream_returning`, `_stream_returning.fake`, `_boom`, `_echo`, `_slow_name`
- `tests/acceptance/d2cef1db3512_the_jobs_board_lists_every_job_get_api_jobs_returns_and_its_count_reconciles_for_the_same_scope.py`: `check`, `_read`, `kept`
- `tests/acceptance/d2cf2a4b5031_telegram_relay_keeps_the_narration_line_on_the_edited_card_same_text_as_the_webui_row.py`: `check`
- `tests/acceptance/d2e58ffba442_one_control_per_rail_job.py`: `_read_spa`, `_spa_tmp`, `check`, `fn`
- `tests/acceptance/d30b36cd0f7f_a_complete_goal_plan_that_is_not_verified_keeps_running_for_a_bounded_number_of_rounds.py`: `check`, `decide`
- `tests/acceptance/d3174ef75e60_url_token_userinfo.py`: `check`, `scrub`
- `tests/acceptance/d326fb635b30_doc_review_stamp_not_stale_at_merge_when_trunk_commits_do_not_touch_the_perimeter.py`: `check`, `git`, `write`, `commit_all`, `main`
- `tests/acceptance/d32eade3d323_autodebug_job_create_no_workers_error_is_actionable.py`: `check`
- `tests/acceptance/d336111d478d_an_out_of_enum_autodebug_failure_mode_is_a_register_check_finding.py`: `check`
- `tests/acceptance/d358eb64c25d_deny_guardrail_proofs.py`: `check`
- `tests/acceptance/d3686d3e1c57_sessions_not_found_returns_the_bug_016_envelope_while_keeping_the_no_such_session_text_for_existing_matchers.py`: `check`
- `tests/acceptance/d40ea115eddd_invalid_reply_recovery.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/d419adfaef60_clear_session_drops_liveness_inflight_turnstate_and_the_interrupted_stamp_so_a_cleared_session_cannot_resume.py`: `check`
- `tests/acceptance/d41e6865221b_every_config_knob_is_webui_settable_and_survives_restart.py`: `check`, `_sha`, `_leaves`
- `tests/acceptance/d4239a5f82cd_paperclip_bot_cli.py`: `check`, `_finish`, `start_fixture`, `start_fixture.Handler`, `start_fixture.Handler.log_message`, `start_fixture.Handler._read_body`, `start_fixture.Handler._json`, `start_fixture.Handler.do_POST`, `start_fixture.Handler.do_GET`, `base_url`, `envelope`, `run_cli`, `frames_of`, `stop`
- `tests/acceptance/d4289f85fa7f_skill_loop_closed.py`: `check`, `_fake_promote`
- `tests/acceptance/d42c81791c83_forced_close_verify.py`: `check`, `run_turn`, `run_turn.fake_stream`, `run_turn.fake_gated`, `kinds_of`, `script_work_then_answer`
- `tests/acceptance/d43a7c6d88bd_harness_wire_label.py`: `_read_spa`, `_spa_tmp`, `check`, `gated_bad`, `run_turn`, `run_turn.fake_stream`
- `tests/acceptance/d43aee059cbc_memory_governance.py`: `check`
- `tests/acceptance/d45625333452_an_agent_row_s_trigger_does_not_occupy_layout_hover_title_plus_the_expanded_body_only.py`: `check`, `_read`
- `tests/acceptance/d456ec040534_diagnostics_bounded_within_one_second_via_a_global_last_good_and_an_external_stale_restart_closes_the_self_heal_bootstrap_gap.py`: `check`, `run`, `_slow`
- `tests/acceptance/d48ae1cfa5ff_git_repos_columns_one_compare.py`: `check`, `block`
- `tests/acceptance/d48ba2f6ea05_memory_integrity.py`: `check`, `call`
- `tests/acceptance/d4a7e10b39c5_guard_resolves_the_dash_c_target_and_stops_naming_the_rejected_door.py`: `check`, `git`, `run_guard`
- `tests/acceptance/d4da06d07f72_cli_docs_cover_every_parser_and_route.py`: `check`, `appears_as_word`, `main`
- `tests/acceptance/d4de18c50ebc_webui_session_ui_state.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/d4e47fcad01a_webui_script_balance.py`: `inline_scripts`, `scan`, `scan.at`, `check_file`, `node_parse`, `check_external`
- `tests/acceptance/d4ecdf5122b0_web_deep_search.py`: `_read_spa`, `_spa_tmp`, `check`, `_stub_search`, `_stub_fetch`, `_stub_llm`
- `tests/acceptance/d4f52acdbc65_after_stage_shadow_scorer_logs_embedding_verdict_next_to_grounding_verdict_never_affects_delivery.py`: `check`, `_fake_embed`, `_shadow_ungrounded`, `_shadow_grounded`, `_shadow_boom`
- `tests/acceptance/d4f7a2b19c83_skill_trigger_floor_drops_noise.py`: `check`, `_names`
- `tests/acceptance/d51b23dd1637_adapter_decisions.py`: `check`, `adapter_rows`
- `tests/acceptance/d52130c4519d_mcp_test_keeps_credentials.py`: `check`, `_FakeSession`, `_FakeSession.__init__`, `_FakeSession._connect_stdio`, `_FakeSession._connect_http`, `_FakeSession.initialize`, `_FakeSession.fetch_tools`, `_FakeSession.close`
- `tests/acceptance/d53b00829962_grep_workspace_path.py`: `check`
- `tests/acceptance/d56c303ce7f1_import_shadow_and_backtrace_anchor.py`: `check`, `_scan`, `_scan.visit`, `_hazards_src`, `_hazards`
- `tests/acceptance/d56ef6bcd2f2_gap_integration_wiring_scheduler_metrics_ride_in_diagnostics_devices_section_reads_through_settings.py`: `check`
- `tests/acceptance/d56f9edfc97e_readback_truth.py`: `_repo`, `check`
- `tests/acceptance/d591b285ce3e_teams_cli.py`: `check`, `Args`, `Args.__init__`, `run`, `run.fake_req`, `call_of`
- `tests/acceptance/d5937b85b7b3_doc_ingest.py`: `_read_spa`, `_spa_tmp`, `check`, `_mini_pdf`
- `tests/acceptance/d5a89d5d80d2_jag465_realtime_vision_links.py`: `_read_spa`, `_spa_tmp`, `check`, `_read`, `_Resp`, `_Resp.__init__`, `_Resp.read`, `_Resp.__enter__`, `_Resp.__exit__`
- `tests/acceptance/d5a8c1e94b72_sessions_send_refuses_a_cited_brief_path_that_does_not_exist.py`: `check`
- `tests/acceptance/d5ef3a787d80_sessions_refresh.js`: `readAssets`, `_loadSessionsOnce`, `main`
- `tests/acceptance/d5ef3a787d80_sessions_refresh.py`
- `tests/acceptance/d6134c4ae952_the_evolution_efficacy_checker_measures_per_edit_before_after_deltas_a_regression_list_and_a_net_verdict.py`: `check`
- `tests/acceptance/d616c1e09583_policy_sample_context.py`: `check`
- `tests/acceptance/d61e17d10da3_the_warm_stt_worker_falls_back_to_the_cpu_sized_default_model_when_cuda_refuses_the_load.py`: `check`, `FakeModel`, `FakeModel.transcribe`, `load_model`, `_Cap`, `_Cap.write`
- `tests/acceptance/d660fefb9cc0_nucleous_inline_python.py`: `check`, `denied`, `allowed`
- `tests/acceptance/d666309a8946_no_duplicate_skill_names_chrome_cdp_only_in_verify_not_core.py`: `check`
- `tests/acceptance/d67539408c61_mobile_chat_gutter.py`: `_read_spa`, `_spa_tmp`, `check`, `phone_block`
- `tests/acceptance/d6b467d5f2a4_failure_register.py`: `check`, `session`, `record`
- `tests/acceptance/d6c5f4fc8eac_supersede_guard.py`: `_read_spa`, `_spa_tmp`, `check`, `_rejected`
- `tests/acceptance/d6eaf763c578_source_control_file_rows_are_one_compact_line_at_every_width.py`: `check`, `_read`
- `tests/acceptance/d7138ea39e81_arch_inventory_coverage.py`: `check`
- `tests/acceptance/d73b425082c8_a_truncated_fs_read_repeated_on_one_path_hands_the_model_the_exact_resume_call_in_the_block_steer_instead_of_re_echoing_the_loop_window.py`: `check`, `_spec`, `run_turn`, `run_turn.fake_stream`, `run_turn.fake_gated`, `script`
- `tests/acceptance/d76702ab754e_one_address_one_store.py`: `_read`, `check`, `files_with`
- `tests/acceptance/d77e057d06bc_criterion_rubric_docs.py`: `check`, `kinds`
- `tests/acceptance/d7acd3275bf7_knowledge_row_grammar.py`: `_read_spa`, `_spa_tmp`, `check`, `_fn`
- `tests/acceptance/d7e39806e6cc_naming_runs_in_parallel_with_the_chat_turn_and_never_swallows_its_stop.py`: `check`, `wait_for`, `fake_name`
- `tests/acceptance/d7fef3f8771a_inspector_bulk_toggle.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/d830c4698349_marketplace_redirect_and_control_stack.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/d832b912ac12_one_kind_per_gate.py`: `check`
- `tests/acceptance/d8367774205c_inspect_arms.py`: `check`, `read`
- `tests/acceptance/d8c273a2eea4_subagents_panel.py`: `_read_spa`, `_spa_tmp`, `check`, `_fake_new_run`
- `tests/acceptance/d92a834675e4_batch_observation_integrity.py`: `check`, `_row`, `_fake_offload`, `_boom`
- `tests/acceptance/d93a5a1c6805_dsml_parameter_bleed.py`: `check`
- `tests/acceptance/d984270486eb_the_diagnostics_report_measures_each_check_s_time_and_names_one_that_took_minutes.py`: `check`, `_Capture`, `_Capture.__init__`, `_Capture.emit`, `_capture_warnings`, `_boom`
- `tests/acceptance/d9877881232f_send_idempotency.py`: `check`, `fake_dispatch`, `_peer_calls`, `_map`
- `tests/acceptance/d9c3df5d1a72_honesty_contract.py`: `_repo`, `check`, `_write`
- `tests/acceptance/d9ec5b4753bb_context_limits_config.py`: `check`, `_src`
- `tests/acceptance/da1794435178_subagent_accepts_aim_and_depth_gate_fires_before_authority.py`: `main`
- `tests/acceptance/da23eb215139_webhook_store_guard.py`: `check`, `shell_denied`, `fs_denied`, `py_denied`
- `tests/acceptance/da274f5041c7_chat_session_header.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/da2da72bd5f4_routine_create_and_update_forward_cron_and_name_so_a_calendar_routine_can_be_scheduled.py`: `check`
- `tests/acceptance/da31997ab339_evidence_scope_round_attestation.py`: `check`, `kinds`
- `tests/acceptance/da4eee36aa04_typography_superbar_and_links.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/da8ae7ef743f_agentcall_read_with_a_job_id_names_job_get_instead_of_no_such_agent.py`: `check`
- `tests/acceptance/daa8986e62f3_doc_plan_spec.py`: `_read_spa`, `_spa_tmp`, `check`, `read`, `session`, `stub_plan`, `stub_spec`, `_set_policy`, `_H`, `_H.__init__`, `_H._send`
- `tests/acceptance/daf110a11a0e_prediction_gate_mandatory_optimizer_janitor_self_edits_skill_prompt_ordering.py`: `check`, `free_pattern`, `entry`, `forge_strict`
- `tests/acceptance/db149a6faacd_janitor_title_is_janitor_autofix_and_a_legacy_title_is_repaired_once.py`: `check`
- `tests/acceptance/db16390df862_complex_organigram.py`: `check`, `wave_of`
- `tests/acceptance/db215d063b70_capability_protocol.py`: `check`
- `tests/acceptance/db3e68b0d5e3_a_leaked_running_registration_is_swept_by_the_hard_ceiling_even_when_foreign_events_keep_arriving.py`: `check`
- `tests/acceptance/db4a5c28f295_teamorg_relations_and_team_toggle.py`: `_read_deck`, `check`
- `tests/acceptance/db4e7181418b_rail_ctx_one_snapshot.py`: `check`, `seed`, `stamp`, `row`
- `tests/acceptance/db5d441cb2b5_a_complete_goal_plan_that_is_not_independently_verified_stops_as_goal_unverified.py`: `check`
- `tests/acceptance/db8293674e3d_architecture_counts.py`: `check`, `modules_in`, `app_imported_root_modules`, `h2_headings`, `toc_entries`, `contents_problems`, `stated`, `wrong`
- `tests/acceptance/dba409538e29_draft_actions_ui.py`: `_read_spa`, `_spa_tmp`, `check`, `run_js`, `act`, `act_err`
- `tests/acceptance/dbddd88e93f9_after_stage_governance_output_guardrail_on_final_answers.py`: `check`, `_spy_audit`, `_spy_audit._audit`, `_boom`
- `tests/acceptance/dbeda5f5b005_compaction_transcript.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/dc56b5ae0fd6_plan_row_wrap.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/dc96e8bf7807_worker_executes.py`: `check`
- `tests/acceptance/dca620f4337b_session_ids_and_sparkle_cache.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/dcd48af41965_every_tool_call_card_carries_the_round_narration_say_across_batch_and_harness_actions.py`: `check`, `_calls`, `_first_arg_is`, `_has_kw`
- `tests/acceptance/dceb18132588_directives_0_9_canonical_rules_no_duplication.py`: `check`, `read`
- `tests/acceptance/dcf2aeafe991_context_menu_placement.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/dd1414e79603_mcp_missing_credential.py`: `check`, `_no_spawn`
- `tests/acceptance/dd480e9b20bb_session_scope.py`: `check`
- `tests/acceptance/dd4eb28a7da4_bestofn_variation.py`: `check`
- `tests/acceptance/ddf4f608d516_trace_store_deny.py`: `check`, `decision`
- `tests/acceptance/de00a9c84822_eval_scoped_config.py`: `check`, `_hash`, `_boom`
- `tests/acceptance/de01daf70fde_run_observation_budget.py`: `check`, `_St`
- `tests/acceptance/de09bf1c9e28_mobile_touch_long_press_and_select_mode_toggle_for_agents_multi_select.py`: `check`, `_read`
- `tests/acceptance/de0dd88d4958_hooks_harness_contract.py`: `check`
- `tests/acceptance/de32f120c199_a_red_diagnostic_blocks_done_until_fixed.py`: `check`, `green`, `err_diag`, `warn_diag`, `clean_diag`
- `tests/acceptance/de5699f5d259_changelog_wrap_readable.py`: `_read_spa`, `_spa_tmp`, `check`, `main`
- `tests/acceptance/de8ef1921a2d_model_economy_wiring.py`: `check`
- `tests/acceptance/decd157f6ffd_preview_views_and_highlight.py`: `_read_spa`, `_spa_tmp`, `check`, `read`
- `tests/acceptance/dee6aa7d941e_team_scope_one_group.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `check`, `block`
- `tests/acceptance/df2063377b69_sandbox_escape_tripwire_redact_evidence.py`: `test_benign_no_signal`, `test_tripwires_fire`, `test_redact_longest_first`, `test_evidence_record`
- `tests/acceptance/df35f2087ab5_a_registered_turn_with_no_heartbeat_is_swept_as_stalled.py`: `check`
- `tests/acceptance/df6e1781dbca_harness_action_envelope.py`: `check`, `_n`, `_sess`, `_node`, `_run_turn`, `_run_turn.fake_stream`, `_benign_gate`, `_genuine_gate`, `_raising_gate`
- `tests/acceptance/df82667b029a_goal_supervisor_continues_after_unverified_turn.py`: `check`
- `tests/acceptance/dface37debc4_new_session_creation_announces_itself_so_an_open_webui_rail_shows_it.py`: `check`, `_boom`
- `tests/acceptance/dfae4efe7c8d_http_public_when_full.py`: `check`
- `tests/acceptance/dfba8c9a9bb2_restart_resumes_only_running.py`: `check`, `main`
- `tests/acceptance/dfbc04e80f8e_compaction_fallback.py`: `_repo`, `check`
- `tests/acceptance/dfc54baf70d1_promoted_tool_dispatch.py`: `check`
- `tests/acceptance/dfe213712f31_gate_integration_regressions.py`: `check`
- `tests/acceptance/e007da55f106_failure_transparency_contract.py`: `check`, `run_turn`, `run_turn.fake_stream`, `run_turn.fake_gated`, `contracts`, `s_hidden`, `s_clean`, `s_retry`
- `tests/acceptance/e01cec5cb41e_readback_gap_once.py`: `check`, `_session`, `_drive`
- `tests/acceptance/e026fdd207b9_the_mic_prefers_the_local_whisper_model_when_the_server_says_it_is_available.py`: `check`, `_between`, `run_scenarios`
- `tests/acceptance/e040bdd8274a_plan_header_truth.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/e0537d43d519_todo_round_budget.py`: `check`, `scoped`, `run_turn`, `run_turn.fake_stream`, `run_turn.fake_gated`, `work`, `script`, `texts`
- `tests/acceptance/e05ba270fc8d_volatile_block_not_repeated.py`: `check`, `_read`
- `tests/acceptance/e0612dfd313b_rail_foot_voice_language_icon_menu_above_more_dots_compact_mobile_toolsbar_gaps_palette_session_click_switches_session_opens_chat_and_reveals_lh_row.py`: `check`, `_read`
- `tests/acceptance/e087a8a5eb33_web_schema.py`: `check`
- `tests/acceptance/e08e1cdeb4bc_editor_fold_toggle_collapses_when_a_folder_is_open_and_expands_when_all_closed_direction_owned_by_the_click_not_by_a_never_fully_open_tree.py`: `check`
- `tests/acceptance/e09ec34f6e28_matrix_verified_record_not_agent_writable.py`: `check`
- `tests/acceptance/e0eb6af1553e_subagent_default_max_steps_is_10000_in_shipped_config_and_code.py`: `check`
- `tests/acceptance/e105c572547d_the_subagents_panel_has_one_generate_button_that_drafts_both_textboxes_and_the_chat_generate_opens_an_edit_window_with_a_format_selector.py`: `check`
- `tests/acceptance/e11bef0929fd_voice_follows_language.py`: `check`
- `tests/acceptance/e137d45d83c8_reuse_hygiene_gate_refuses_unrelated_stale_session_and_records_override.py`: `check`, `seed`, `_boom`
- `tests/acceptance/e161b27112c1_ui_audit_surfaces.py`: `_read_spa`, `_spa_tmp`, `_read`, `check`, `_slice`
- `tests/acceptance/e186b8742475_preview_survives_rerender.py`: `_read_spa`, `_spa_tmp`, `check`, `fn`
- `tests/acceptance/e1a74c0b9f28_a_fresh_turn_never_reuses_a_stale_turns_started_ts.py`: `check`
- `tests/acceptance/e1bc47d8e723_cli_command_cases.py`: `check`, `Args`, `Args.__init__`, `run`, `run.fake_req`, `body_of`, `_parse`, `_parse.fake_req`
- `tests/acceptance/e1c3111281c7_the_system_prompt_is_rebuilt_and_re_sent_on_every_turn_including_the_first_one_after_a_compaction.py`: `check`, `_read`
- `tests/acceptance/e1c78bf10f5e_telegram_binding_guard.py`: `check`, `shell_denied`, `fs_denied`, `py_denied`
- `tests/acceptance/e1ccd0c64975_no_acceptance_test_calls_routing_save_config_without_redirecting_longrun_routing_local.py`: `check`, `_calls_routing_writer`, `_sets_redirect`, `_points_at_checkout`, `_read`
- `tests/acceptance/e1d567589559_agentcall_namespace_covers_the_full_delegation_lifecycle_reusing_existing_engines.py`: `check`, `src`, `_fake_arch_execute`, `_fake_send`, `_fake_wait_on`, `_fake_abort`, `_FakeJobs`, `_FakeJobs.get`
- `tests/acceptance/e1d74b2a55ab_answer_discipline.py`: `check`
- `tests/acceptance/e1ec6136c323_fs_edit_aliases.py`: `check`
- `tests/acceptance/e1eecfed70f8_fs_edit_heals_a_unique_stale_search_by_whitespace_and_blank_line_tolerant_re_anchor_and_refuses_when_ambiguous.py`: `check`, `edit`
- `tests/acceptance/e208a83ea803_stale_pending_proposal.py`: `_read_spa`, `_spa_tmp`, `check`, `put`
- `tests/acceptance/e257f77e3fac_team_fixes_b.py`: `check`, `_read`
- `tests/acceptance/e27abe503086_embed_and_rerank_honour_longrun_offline_killswitch_no_socket.py`: `check`, `_fake_post`, `_fake_transport`
- `tests/acceptance/e27dac666b0f_promotion_impact.py`: `check`, `_call`, `write_history`, `verdict`
- `tests/acceptance/e29550d6b75a_evo_worktrees.py`: `check`, `_git`, `call`
- `tests/acceptance/e2c1a9b3d4f5_bridge_branch_writes_its_trace.py`: `check`
- `tests/acceptance/e2c520a163a9_shell_fixes.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/e3023adbf582_reply_not_placeholder.py`: `check`, `read`
- `tests/acceptance/e30f1a840eff_editor_code_type_scale.py`: `_read`, `check`, `_px`
- `tests/acceptance/e320b82742e8_memory_failure_attribution.py`: `first_missing`
- `tests/acceptance/e32ebb071ceb_subagent_session_stop_threading.py`: `check`, `test_threading`, `test_threading.fake_spawn`, `test_threading.fake_collect`, `test_record_carries_session`
- `tests/acceptance/e335cb9db3b5_malformed_tail_call.py`: `check`
- `tests/acceptance/e33aea0c8463_agent_config_dir_is_not_writable.py`: `check`
- `tests/acceptance/e3684d931378_chat_core.py`: `check`, `run_turn`, `run_turn.fake_gated`, `run_turn.fake_stream`, `blocked`, `gated_ok`, `script_ok`, `gated_bad`, `script_bad`, `script_sub`, `_fake_spawn`, `_fake_collect`, `script_plain`, `script_current_plan`, `script_plan`, `script_close_todos`
- `tests/acceptance/e3a21d370ddd_architect_cli.py`: `check`, `Args`, `Args.__init__`, `run`, `run.fake_req`, `one`
- `tests/acceptance/e3ba9d63482f_prefix_score.py`: `check`, `card`
- `tests/acceptance/e3bbbe48db0b_unknown_config_key.py`: `check`, `_by_key`
- `tests/acceptance/e3d1b9f84ea0_skill_compile_repair_conflict.py`: `check`, `producer`
- `tests/acceptance/e3d9c6a401f8_mid_turn_auto_compaction_fires_when_the_inherited_transcript_is_over_the_trigger.py`: `check`, `fake_compact`
- `tests/acceptance/e4034fa00179_ignored_arg_empty_and_identical_cap.py`: `check`
- `tests/acceptance/e4084fdfa941_market_detail_and_origin.py`: `_read_spa`, `_spa_tmp`, `src`, `check`, `between`, `fn`
- `tests/acceptance/e40d407a1b3d_improve_cli.py`: `check`, `Args`, `Args.__init__`, `run`, `run.fake_req`, `one`
- `tests/acceptance/e40d80036afb_decision_hooks.py`: `check`, `_set_mode`
- `tests/acceptance/e43fa2d1a03a_no_drift_past_the_ruff_ratchet_and_the_dead_repo_root_import_stays_gone.py`: `check`, `_venv_bin`
- `tests/acceptance/e46ca2146105_tool_footprint.py`: `check`
- `tests/acceptance/e49d87829368_a_failed_context_items_read_names_the_failure_and_never_renders_as_an_empty_context.py`: `check`, `_extract_fn`
- `tests/acceptance/e4c1f0a7b2d3_tg_upload_voice_and_photo_put_chat_id_in_the_multipart_body.py`: `check`, `Resp`, `Resp.read`, `Resp.close`, `probe`, `probe.opener`
- `tests/acceptance/e4e67d606287_the_shipped_embedding_default_is_a_cheap_powerful_model_and_provider_errors_are_not_masked.py`: `check`, `src`
- `tests/acceptance/e4fec2011224_webuiconfig_sync_survives_restart.py`: `check`, `_read`, `_dirty`
- `tests/acceptance/e50c80813b7f_queued_message_visible.py`: `_read_spa`, `_spa_tmp`, `check`, `between`
- `tests/acceptance/e51dcd2fb7bd_generalized_failure_autopilot_for_jobs_incident_handler.py`: `check`, `ok_retry`, `ok_verify`, `boom`
- `tests/acceptance/e52ff67e4f2d_retrieval_query_is_the_user_s_own_request_never_the_augmented_message.py`: `check`
- `tests/acceptance/e559f57ef3fa_every_shipped_config_value_is_inside_its_webui_form_bound_so_diagnostics_never_reports_invalid_saved_setting.py`: `check`, `_value_issues`, `_field`
- `tests/acceptance/e55f946f1f98_api_types.py`: `check`, `nocall`, `read`
- `tests/acceptance/e56c11a133f9_batch_lanes.py`: `check`, `_ev`
- `tests/acceptance/e5ada2c26500_skill_retention.py`: `check`, `retention_of`, `write_history`, `rows`
- `tests/acceptance/e5b2c9df4a17_bridge_trace_appends.py`: `check`
- `tests/acceptance/e5c1a7b39d24_mandate_prose_image_paths_prepared_pixels_turn_model_identity_badge_issue_count_no_phantom_resume.py`: `check`, `_read`, `_png`, `_png._chunk`, `_jpeg_size`, `_badge`, `_reset`, `_sess`, `_deliver`
- `tests/acceptance/e5e95e78dede_job_comments.py`: `_read_deck`, `check`, `_H`, `_H.__init__`, `_H._send`
- `tests/acceptance/e61026f4cd56_autodebug_corpus_reverify_reopens_a_fixed_entry_whose_pin_fails_and_keeps_a_passing_one_closed.py`: `check`, `entry`
- `tests/acceptance/e63d2d6a8f3c_verify_promote_consistency.py`: `check`, `draft`, `rewrite`, `verified`, `promoted`
- `tests/acceptance/e64027804e92_stop_during_model_load_returns_without_opening_the_socket.py`: `check`, `_spy_open`, `_cancel_after_first`, `_fatal_then_transient`
- `tests/acceptance/e68b7f7dd7cb_session_tools.py`: `check`
- `tests/acceptance/e697a7882871_team_delete_removes_an_empty_team_verifies_the_postcondition_and_a_second_delete_is_an_idempotent_already_absent_success.py`: `check`
- `tests/acceptance/e6c1653c85ca_gitref_mobile_chips.py`: `_read_spa`, `_spa_tmp`, `check`, `block`
- `tests/acceptance/e6cce48e8631_context_breakdown_per_item_tokens_sorted.py`: `check`, `_sorted_desc`
- `tests/acceptance/e6d60754c5f1_chat_trace_policy.py`: `_policy`, `check`, `status`
- `tests/acceptance/e6e742a94ee8_evolve_review_runs_the_ai_reviewer_pass_on_the_reviewer_role_and_keeps_the_deterministic_signals.py`: `check`, `_git`, `_write`, `_fake`, `_boom`, `_count`, `_git_fail`, `_ga_boom`
- `tests/acceptance/e6f99138acd1_evolve_status_names_unmerged_worktrees_branches_ahead_dirty_trees_and_git_problems.py`: `check`, `_git`, `_mk_repo`
- `tests/acceptance/e702dc706d75_batch_invalid_item_carries_the_top_level_did_you_mean_suggestion.py`: `_Av02`, `_Av02.registry`, `_Av02.registry.tool_names`, `_Av02.normalize_tool_args`, `_Av02.gated_call`, `check`
- `tests/acceptance/e70e69a81b16_oldplan_gap_and_zero_research.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/e743591a0809_session_scan.py`: `check`, `_call`, `_boom`
- `tests/acceptance/e746cb6dedf8_harness_prompt_hardcodes_rsi_recursive_self_improvement_self_medication_class_fix_agent_creation_rules_and_references_coding_standards.py`: `check`
- `tests/acceptance/e74e6ec3968a_session_inbox_is_a_durable_typed_per_session_event_store_with_compat_steering_shims_living_outside_the_sessions_dir.py`: `check`
- `tests/acceptance/e78f01f5a372_peek_empty_ledger_falls_back_to_a_model_summary_shared_by_chapters_list.py`: `check`, `_boom`
- `tests/acceptance/e79f10bd7a49_battery_tree_reuse.py`: `check`, `mk_run`, `summ`
- `tests/acceptance/e7acd0016115_verifier_continue_never_relaunches_after_a_blocking_stop.py`: `check`, `_read`
- `tests/acceptance/e7be27eb57df_review_checklist_commit_group_header_carries_one_disclosure_caret_not_two.py`: `check`
- `tests/acceptance/e7f1b410adab_agent_numbers_reuse.py`: `check`, `_store`, `_put_store`, `_sess`, `_num`
- `tests/acceptance/e7fc3b86c8d5_self_knowledge_version.py`: `check`, `read`
- `tests/acceptance/e80a9cb9daa7_approval_card_folds_as_turn_work_at_arrival_and_the_rh_inbox_keeps_a_decided_history.py`: `_read_spa`, `check`
- `tests/acceptance/e81f32706e03_delivery_library_owns_send_wait_abort_sessions_and_agentcall_are_thin_shells.py`: `check`, `src`
- `tests/acceptance/e822085cbe0e_a_model_call_failure_never_ends_the_run_abruptly_retries_bounded_and_closes_with_the_precise_control_cause.py`: `check`, `boom_stream`, `quota_stream`
- `tests/acceptance/e8372b552f72_ui_meta_stack.py`: `_read_spa`, `_spa_tmp`, `check`, `src`, `block`
- `tests/acceptance/e83ca12c56f7_finish_summary_verbatim.py`: `check`
- `tests/acceptance/e8dbaa6eebdf_graph_engineering_core_skill_exists_and_the_system_prompt_references_it_mandatorily_states_the_evolve_review_rule_for_codebase_changes_and_declares_the_15k_token_budget_on_its_first_line.py`: `check`, `read`
- `tests/acceptance/e8dbd82cd7aa_failure_modes.py`: `_read_spa`, `_spa_tmp`, `_read`, `check`
- `tests/acceptance/e92ab9a96070_ckpt_approvals_delete.py`: `check`, `FakeSrv`, `FakeSrv.load_plan`, `FakeSrv.load_tasks`, `FakeSrv.load_session`, `FakeSrv.save_plan`, `FakeSrv.save_tasks`, `FakeSrv.save_session`
- `tests/acceptance/e9331c16138c_subagent_failure_shows_its_reason.py`: `check`
- `tests/acceptance/e93979c984c6_symbol_only_plan_marks_same_colors_both_surfaces_28px_phone_rail_buttons_stacked_mobile_git_view_wraps_top_branch_file_meta_diff_single_column.py`: `check`, `_read`
- `tests/acceptance/e93d4b71c8a5_self_target_is_true_when_the_resolved_repo_is_the_harness_even_without_the_flag.py`: `check`, `_T`, `_T.__init__`
- `tests/acceptance/e94969af6f50_a_parked_subagent_run_says_it_is_not_auto_resumed_and_names_the_resume_door.py`: `check`, `_stub_resume`, `_write_rec`, `_reset_calls`, `_on_done`, `_flaky_resume`
- `tests/acceptance/e9707a366cfc_upstream_feedback_chain.py`: `check`, `feedback_lines`, `make_job`
- `tests/acceptance/ea04e30a87d9_trace_policy.py`: `check`, `_trace`
- `tests/acceptance/ea0f93cdcc63_never_fired_guardrail_proof.py`: `check`
- `tests/acceptance/ea17e431e583_worktree_battery_the_home_tripwire_must_never_block_a_test_s_own_scratch_when_the_worktree_sits_under_the_live_data_home_while_still_blocking_an_absolute_write_into_the_live_home.py`: `check`, `_read`, `_run`, `_scenario`
- `tests/acceptance/ea72188fbeba_service_restart_keeps_in_flight_detached_work_alive_via_killmode_process.py`: `check`, `_active_directives`
- `tests/acceptance/ea792c737b15_the_doc_keeper_routine_is_ensured_at_boot_and_read_back_from_the_registry.py`: `check`, `_src`
- `tests/acceptance/ea81e121db8d_failure_text.py`: `check`
- `tests/acceptance/ea97b241b66f_rail_icon_state.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/eaae034f7b02_web_card_pins.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/eab7b5e9a725_evolve_retire_and_failures.py`: `check`, `fake_remove`, `record`
- `tests/acceptance/eab7b685a001_persist_concurrent_append_cap.py`: `check`, `msg`, `_worker_a`, `_worker_b`
- `tests/acceptance/eb37abbf6d58_thresholded_release.py`: `check`, `_prop`, `_read`, `_nocall`
- `tests/acceptance/eb46bf19847d_parked_checkpoint_only_turns_resume_at_boot_and_rollback_names_the_broken_worktree.py`: `check`, `_git`, `run_wd`
- `tests/acceptance/ebc94c70eada_domain_adapters.py`: `check`, `ad`, `_editor`, `_runner`
- `tests/acceptance/ec021d5524a9_shared_dragsort.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `_read`, `check`
- `tests/acceptance/ec02b5a4869a_optimizer_reasoning_off.py`: `check`, `_Resp`, `_Resp.__init__`, `_Resp.read`, `_ok`, `_has_off_hint`, `_has_any_reasoning_key`, `fake_ok`, `fake_reject`, `fake_len`
- `tests/acceptance/ec076267035b_context_items_single_render.py`: `check`, `_counting_sections`
- `tests/acceptance/ec34604a7c78_job_todos.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `check`, `read`
- `tests/acceptance/ec4c85d6484b_job_state_resuming_overlay_20261230.py`: `check`
- `tests/acceptance/ec59f9086383_cli_doc_route_coverage.py`: `check`, `_norm`, `section3_rows`, `missing_routes`
- `tests/acceptance/ec9aa19b8452_editor_dock_tree_buttons_are_frameless_and_the_path_row_is_click_to_copy.py`: `check`
- `tests/acceptance/eca5b40052bd_ungraded_policy.py`: `check`, `row`
- `tests/acceptance/eca662bd36ea_compact_to_sync_rows_and_longer_mic_silence_window.py`: `check`
- `tests/acceptance/ecfaf3139b4a_not_found_hint.py`: `check`
- `tests/acceptance/ed019c2c3302_env_assign_substitution.py`: `check`, `denied`, `subject`
- `tests/acceptance/ed0fc41bb5d0_goal_verify_and_delegation.py`: `_read_spa`, `_spa_tmp`, `check`, `mk_session`, `write_graph`, `node`, `agent`, `_call_goal`
- `tests/acceptance/ed1e37a4b26d_cli_control_deny.py`: `check`
- `tests/acceptance/ed3a3ce3a1e6_fs_read_observation.py`: `check`
- `tests/acceptance/ed5465b9220d_hard.py`: `check`, `wsdir`, `_write`, `_add`, `_SilentResp`, `_SilentResp.__init__`, `_SilentResp.__init__._Fp`, `_SilentResp.__init__._Fp.settimeout`, `_SilentResp.__enter__`, `_SilentResp.__exit__`, `_SilentResp.readline`, `_open_dies`, `_fake_router`
- `tests/acceptance/ed63b26650fa_settings_wire.py`: `check`, `nocall`, `read`
- `tests/acceptance/ed78b89afce3_proven_guardrail_removal.py`: `check`, `_spec_plain`, `_spec_none`, `_spec_ns`, `_spec_fixture`
- `tests/acceptance/ed8639548139_difficulty_tier_routing_and_per_step_model_selection_with_policy_gate.py`: `check`
- `tests/acceptance/ed8caaea09ec_vault_secrets_values_resolve_from_the_encrypted_vault_set_key_writes_there_status_never_leaks_a_value.py`: `check`, `child`
- `tests/acceptance/ed97c186abba_sj_restart_reap.py`: `check`, `ledger`, `run_with_spy`, `run_with_spy._spawn`, `run_with_spy._collect`
- `tests/acceptance/ed9972d368bb_subjob_natural_order.py`: `_read_deck`, `check`, `read`
- `tests/acceptance/eda9a7d5caf1_architect_name_address.py`: `check`
- `tests/acceptance/edb5dddecbaa_review_gitlens_view.py`: `_read_spa`, `_spa_tmp`, `check`, `sh`, `write`, `_stub`, `_boom`
- `tests/acceptance/edd3b7afb728_inflight_resume_exception_path_does_not_publish_a_bare_chat_done.py`: `check`, `_drive`, `_drive._boom`
- `tests/acceptance/edf05cde9c8d_clear_drops_the_display_cutoff_so_a_wiped_session_renders_its_new_transcript.py`: `check`, `_msgs`
- `tests/acceptance/ee0747aee75a_memory_anchors.py`: `check`, `card`
- `tests/acceptance/ee219e3925f1_cost_ledger_records_caller_role.py`: `check`
- `tests/acceptance/ee252cba0047_prompt_prefix_stability.py`: `check`, `main`
- `tests/acceptance/ee27e87687c1_midwork_close.py`: `check`, `_act`, `gated_ok`, `FakeStream`, `FakeStream.__init__`, `FakeStream.__call__`, `run_turn`, `_verdict_once`
- `tests/acceptance/ee2f020cb216_a_turn_that_only_re_reads_identical_bytes_amid_rotating_harness_injections_stops_no_progress_by_the_fact_free_cap_never_by_a_repeat_stop.py`: `check`, `_tool`, `prog`, `run_turn`, `run_turn.fake_stream`, `run_turn.fake_gated`, `stop_reason`, `transcript`, `script_i`, `script_j`
- `tests/acceptance/ee43ec1c2b41_pin_lanes_classify_from_header_metadata.py`: `check`, `_pin`
- `tests/acceptance/ee456415f4c3_rail_runtime_top_and_cmp_ring.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/ee49a1c6ebb0_resume_finishes_plan.py`: `check`, `_write`, `_read`, `run_turn`, `run_turn.fake_stream`, `run_turn.fake_gated`
- `tests/acceptance/ee6b13473e63_tool_policy_orphans.py`: `check`, `_set_cfg`
- `tests/acceptance/ee82cdfb1059_ui_now_bar.py`: `_read_spa`, `_spa_tmp`, `check`, `run_js`, `state`
- `tests/acceptance/ee8744d8e276_evolution_history_pruner.py`: `check`, `fake_model`
- `tests/acceptance/ee89181a5a15_harness_status_tool.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/ee989e12bb10_requirement_replan_cost.py`: `check`, `close`, `kinds`
- `tests/acceptance/ee9e5ff6df79_remains_loop_decides_continuation_from_the_closing_remains_block_under_the_round_cap.py`: `check`
- `tests/acceptance/ef114a8c7f4e_a_semantic_conflict_across_different_files_is_caught_by_running_both_sides_acceptance_pins_on_the_merged_tree.py`: `check`, `git`, `write`, `make_repo`, `env`, `worktree`
- `tests/acceptance/ef1b21afffb4_mcp_workspace_gate.py`: `check`
- `tests/acceptance/ef1c59a54b4f_artifact_demo_scan.py`: `check`, `touch`
- `tests/acceptance/ef493c9c02e3_optimizer_delta.py`: `check`, `seed`, `proposals_on_disk`
- `tests/acceptance/ef51ba6baf87_frontier_round163.py`: `check`
- `tests/acceptance/ef58d1baea45_compaction_mode.py`: `check`, `read`, `summarizer`
- `tests/acceptance/ef5c5dd4d36f_resume_starts_a_goal_turn.py`: `_read_spa`, `_spa_tmp`, `check`, `src`, `fake_worker`
- `tests/acceptance/ef9a10b65065_voice_language_control_it_en_auto_reaches_both_paths.py`: `_read_spa`, `check`, `_strip_comments`
- `tests/acceptance/ef9a84e305a5_lhb.py`: `check`, `write`, `make_task`
- `tests/acceptance/efba366a3d6c_a_stamp_only_arch_restamp_mints_no_commit_until_the_lag_cap_content_always_lands.py`: `check`, `_git`, `_write`, `_mk_repo`, `_branch`, `_env`, `_head`, `_porcelain`, `_comment_only`, `_add_src_file`
- `tests/acceptance/efbcaac52d63_slash_command_targets_session.py`: `_read_spa`, `_spa_tmp`, `check`, `_between`
- `tests/acceptance/efcbae2aa223_frameless_controls_and_policy_feedback.py`: `_read_deck`, `check`
- `tests/acceptance/efdaeea399a6_self_repair_autostart.py`: `check`, `pub_capture`, `restore_pub`, `fake_launch`, `clear_launch`, `boom`, `open_chat`, `closing_chat`, `_fake_ack`, `_fake_restart`, `_experiment`, `_answers`, `_fake_merge`, `_boom_launch`
- `tests/acceptance/f039781bf882_bare_action_marker.py`: `check`
- `tests/acceptance/f04b43dfc154_kb_global_scope_and_ids.py`: `check`
- `tests/acceptance/f0ab54774c16_subagent_todo_write_update_loop_v2.py`: `test_todo_write_creates_real_nodes`, `test_todo_update_advances_and_requires_evidence`, `test_todo_actions_refuse_without_run_graph`, `_fresh_graph`, `_standalone`
- `tests/acceptance/f0f212752b76_child_frames_carry_the_parent_session.py`: `check`, `_collector`
- `tests/acceptance/f103ce67d18b_redirect_ssrf.py`: `check`, `hop`
- `tests/acceptance/f115ff90e6ff_service_staleness.py`: `check`, `_mk`
- `tests/acceptance/f11c4a92b7e0_transcript_containment_at_every_level_of_the_tree.py`: `check`, `_rule`, `_cv`, `_cis`
- `tests/acceptance/f1203f585afb_market_plugin_import.py`: `_read_spa`, `_spa_tmp`, `check`, `write`, `pkg`
- `tests/acceptance/f131dc3e77f7_artifact_verification_policy.py`: `_repo`, `check`
- `tests/acceptance/f14e4a036039_pdf_fallback_ref.py`: `check`, `_make_run`, `_make_run._fake_run`
- `tests/acceptance/f17ab1cfcc2e_harness_snapshot.py`: `read`, `SnapshotBuild`, `SnapshotBuild.setUp`, `SnapshotBuild.tearDown`, `SnapshotBuild.test_package_contains_matched_inputs_and_verifies`, `SnapshotBuild.test_same_inputs_produce_the_same_digest`, `SnapshotBuild.test_workspace_agents_is_not_duplicated_in_the_rules_snapshot`, `SnapshotBuild.test_variant_changes_only_the_declared_delta`, `SnapshotBuild.test_delta_paths_outside_the_candidate_surface_are_refused`, `SnapshotBuild.test_oversized_package_is_refused_and_cleaned`, `SnapshotBuild.test_remove_refuses_paths_it_did_not_reserve`
- `tests/acceptance/f18491200fe6_matrix_nucleous_guard.py`: `_read_spa`, `_spa_tmp`, `check`, `_guarded_peer`
- `tests/acceptance/f1b9cfc1677c_summarizer_analysis_scratchpad_stripped_from_summary_blocks_and_fold_cause_names_the_real_merge_kind.py`: `check`, `_fake_factory`, `_fake_factory._fake`, `_carried`
- `tests/acceptance/f1c810e0d06a_gate_precedence_order.py`: `check`, `merged`, `raw`, `beats_full`
- `tests/acceptance/f1d26a5d08b4_tool_progress_live.py`: `check`, `_fake_impl`, `_raising_impl`
- `tests/acceptance/f1e54e1ff7e5_the_otlp_export_encoder_turns_local_run_spans_into_an_otlp_json_document_and_validates_the_wire_shape.py`: `check`, `_boom`
- `tests/acceptance/f1f996417112_resident_default_workspace_is_the_harness_repo_and_the_role_seed_is_agent_agnostic.py`: `check`, `_ws_of`, `_arch_section`
- `tests/acceptance/f289942ac8d2_settings_no_chips_no_frames.py`: `_read_spa`, `_spa_tmp`, `check`, `_fn`, `_tokens`
- `tests/acceptance/f2cccda1d96f_verifier_mutations.py`: `check`, `mk`
- `tests/acceptance/f2eb3ff6602c_repair_drafts_refresh.py`: `check`, `_fake_candidates`
- `tests/acceptance/f307c773695c_grep_skips_dot_dirs_todo_write_refuses_an_empty_payload_a_drifted_trailing_key_after_a_call_stays_a_call.py`: `check`, `_ev`, `_session`
- `tests/acceptance/f312d13bf35c_arch_first_prompt_editor_header_icon_actions_non_modal_diff_panel_mobile_bottom_bar_is_the_single_navigation.py`: `check`, `_read`
- `tests/acceptance/f31a127f50a8_observation_transport_selection.py`: `check`
- `tests/acceptance/f325adfd01e8_counterfactual_step.py`: `check`, `Args`, `Args.__init__`, `fake_req`
- `tests/acceptance/f35c3180dcb9_the_speculation_group_predicts_the_next_tool_from_history_and_gates_a_draft_behind_a_fail_closed_side_effect_allowlist.py`: `check`
- `tests/acceptance/f36dc8cfc8f1_env_denied_by_name.py`: `check`, `verdict`
- `tests/acceptance/f3736681579c_stop_scoped.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/f378fa7aba8d_jag464_mcp_diagnostics.py`: `_read_spa`, `_spa_tmp`, `check`, `_read`, `_EmptySession`, `_EmptySession.__init__`, `_EmptySession._connect_stdio`, `_EmptySession.initialize`, `_EmptySession.fetch_tools`, `_EmptySession.close`, `_NoReplyQueue`, `_NoReplyQueue.get`, `_MemoryStdin`, `_MemoryStdin.write`, `_MemoryStdin.flush`, `_LiveProcess`, `_LiveProcess.__init__`, `_LiveProcess.poll`, `_ClosedStdoutProcess`, `_MalformedStdoutProcess`, `_ExitedSession`, `_OneToolSession`, `_OneToolSession.__init__`, `_OneToolSession.fetch_tools`, `_initialize_with`, `_initialize_with._fake_send`, `_BlockedSession`, `_BlockedSession.__init__`, `_BlockedSession.connected`, `_BlockedSession.close`, `_ExitedProcess`, `_ExitedProcess.poll`, `_SpawnedProcess`, `_SpawnedProcess.poll`, `_fake_which`, `_fake_popen`, `_raise_http_error`, `_InspectingExternalTools`, `_InspectingExternalTools.values`, `_InspectingExternalTools.values._probe_lock`, `_LockCheckingSessions`, `_LockCheckingSessions.__init__`, `_LockCheckingSessions.copy`, `_LockCheckingSessions.copy._probe_status_lock`, `_upsert_without_write`, `_upsert_without_write._unexpected_persist`
- `tests/acceptance/f383848a7aa7_voice_stop_and_live.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/f3cfc9ee05c8_git_follows_context_and_tip_scroll.py`: `_read_spa`, `_spa_tmp`, `check`, `block`, `_mk`
- `tests/acceptance/f3e08cc8fb24_market_sync.py`: `check`, `fake_fetch_json`
- `tests/acceptance/f3f81935554b_team_header_drag.py`: `_read_deck`, `_read`, `check`
- `tests/acceptance/f448eee4680d_malformed_policy_regex.py`: `check`
- `tests/acceptance/f45cd3852718_foreign_dotted_prefix_on_a_real_tool_strips_to_the_canonical_name_through_the_wire_decoder.py`: `check`
- `tests/acceptance/f4a6829bb4e1_harness_action_discovery.py`: `check`
- `tests/acceptance/f4c9387828fb_evo_restore_tag_no_clobber.py`: `check`, `_git`
- `tests/acceptance/f523e771060d_settings_forms.py`: `_read_spa`, `_spa_tmp`, `check`, `_read`, `_leaves`, `_prefix_hit`, `_schema_paths`, `_field`, `_fake_save`
- `tests/acceptance/f52a2b305d6d_nucleous_ancestor_removal.py`: `check`, `denied`, `allowed`
- `tests/acceptance/f532454e1055_subagent_todos.py`: `check`
- `tests/acceptance/f549a369a673_an_installed_longrun_page_stays_visible_while_a_new_service_worker_waits.py`: `check`, `read`
- `tests/acceptance/f55cc5cdb45d_hook_matcher_error.py`: `check`, `write`
- `tests/acceptance/f5afd16bb84f_boot_url_hides_token.py`: `check`, `_NotTty`, `_NotTty.isatty`, `_Tty`, `_Tty.isatty`
- `tests/acceptance/f5b8e0630c39_org_roster_emits_tree_order_so_depth_indent_names_the_real_manager.py`: `check`, `team_lines`, `_nearest_shallower`
- `tests/acceptance/f5cb29499703_reply_not_markup.py`: `check`, `read`
- `tests/acceptance/f60f7e6172a1_a_real_content_conflict_still_reports_the_word_conflict_plus_the_file_list.py`: `check`, `git`
- `tests/acceptance/f62f8a082369_artifacts_scope_and_placements.py`: `_read_spa`, `_spa_tmp`, `check`, `block`
- `tests/acceptance/f64aa8ed0b71_static_prompts_never_hardcode_team_roster_delegation_is_autodiscovered_via_live_tools.py`: `check`
- `tests/acceptance/f6a5d3aa505c_subagent_child_edit_card_reuses_same_diff_panel_and_stat_as_main_thread.py`: `check`
- `tests/acceptance/f6c63c70a050_improvement_panel_wires_the_repair_loop_and_draft_discard.py`: `check`, `_read_spa`, `draft`
- `tests/acceptance/f6ca648ac44a_witness_reads_escapes.py`: `check`
- `tests/acceptance/f6d86d27e091_goal_ai_drafts_a_future_objective_and_the_panel_shows_a_readable_verdict.py`: `check`, `_read`
- `tests/acceptance/f7039e71ba49_rsi_opt_out.py`: `check`, `_boom`
- `tests/acceptance/f7195911f196_lesson_team_field_round_trips_through_consolidate_and_the_reflect_write_path.py`: `check`, `_fake_stream`
- `tests/acceptance/f7425929b107_human_ask_flag_framing.py`: `check`
- `tests/acceptance/f748bff535b8_telegram_fetch_image_url.py`: `check`, `FakeResp`, `FakeResp.__init__`, `FakeResp.read`, `FakeResp.__enter__`, `FakeResp.__exit__`, `with_resp`, `boom`, `FakeClient`, `FakeClient.__init__`, `FakeClient.send_photo`
- `tests/acceptance/f7be8db49274_stale_rule_policy.py`: `check`
- `tests/acceptance/f7c0a1b2e3d4_context_files_exact_zero_drop.py`: `check`, `_no_zeros`, `_counts_match`
- `tests/acceptance/f83abd7d6bb1_promoted_tool_not_a_dead_end.py`: `check`, `_root`
- `tests/acceptance/f83be59d9f00_an_offloaded_observation_points_the_model_at_the_one_call_context_grep_recovery_path.py`: `check`
- `tests/acceptance/f84759d809b1_an_evolve_write_refusal_and_status_agree_on_the_real_cause_a_generic_target_with_no_git_repository_is_never_blamed_on_the_operator_self_switch_and_status_never_prints_the_literal_none.py`: `check`, `_git`, `_mk_repo`
- `tests/acceptance/f8537e9a2012_grant_does_not_widen_scope.py`: `check`, `_grant`
- `tests/acceptance/f853eef9ef04_filtersort.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `check`, `src`
- `tests/acceptance/f8814d476d4c_marketplace_mcp_install_activates_and_hotloads.py`: `check`, `write_local`
- `tests/acceptance/f88a9582c155_autosave_and_config_sync.py`: `_read_spa`, `_spa_tmp`, `check`, `_body`
- `tests/acceptance/f89b8b7611e3_the_latency_budget_checker_computes_p95_turn_latency_stats_a_budget_verdict_and_a_saturation_list.py`: `check`, `near`
- `tests/acceptance/f8c00affa37e_sessions_rail_groups_by_project_workspace_with_folder_title_drag_sort_and_shared_filter.py`: `check`, `_read`
- `tests/acceptance/f8c775e91f5c_onboard_shipped_providers_generic.py`: `check`, `read`, `_host`, `_is_private_host`
- `tests/acceptance/f8c7d10b4f88_graph_lanes_past_six_never_overlap_each_keeps_its_own_column.py`: `check`
- `tests/acceptance/f8e407f44704_knowledge_notebook_scope.py`: `check`
- `tests/acceptance/f8f4bccc2e85_effect_semantics_defects.py`: `check`, `kinds`, `found`
- `tests/acceptance/f90f549a48ff_memory_inventory_truth.py`: `check`
- `tests/acceptance/f91a36263962_touch_long_press_drag_must_not_open_context_menu_on_sidebar_handles.py`: `check`, `src`
- `tests/acceptance/f949b6636c4f_the_live_chat_user_bubble_carries_the_same_attachment_chips_as_a_reload.py`: `check`
- `tests/acceptance/f961feac94bf_turn_channels.js`: `readAssets`, `send`, `_bindRenderStream`, `attachTurn`, `_resumeTurnFromFeed`
- `tests/acceptance/f961feac94bf_turn_channels.py`
- `tests/acceptance/f965e3f1383b_mobile_topbar_and_img_link.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/f96cb51739dc_slides_and_sheet_views.py`: `_read_spa`, `_spa_tmp`, `_read`, `check`
- `tests/acceptance/f97836b19afb_parallel_batch_subagent_results_close_the_card_they_belong_to_not_the_last_pending_card.py`: `check`, `_read`
- `tests/acceptance/f99c4eeb98d3_swe_screen_gate.py`: `check`, `verdict`
- `tests/acceptance/f9de68340d7a_run_visibility_panel.py`: `_read_spa`, `_spa_tmp`, `_read`, `check`, `_blocking_run`
- `tests/acceptance/f9eda2e15f59_title_is_a_live_field.py`: `check`
- `tests/acceptance/fa0b5042f399_the_model_answer_is_secret_scrubbed_at_the_output_choke_point_diagram_output_filter.py`: `check`, `run_turn`, `run_turn.fake_stream`, `persisted`, `final_text`
- `tests/acceptance/fa3b4b3403d4_job_dep_no_deadlock.py`: `check`, `job`
- `tests/acceptance/fa8e6aa58a9b_memory_true_delete.py`: `check`, `mids`, `on_disk`
- `tests/acceptance/faa9ec838044_self_info_staged_args.py`: `check`, `base_rep`, `policy_of`
- `tests/acceptance/fab07ee124d0_control_api_host_aliases.py`: `check`
- `tests/acceptance/fabfc84394c5_tariff_hypergraph_belief.py`: `check`, `close`, `kinds`
- `tests/acceptance/fad65c1201cc_acceptance_file_naming.py`: `check`
- `tests/acceptance/fadff6cf8575_teams.py`: `check`, `FakeHandler`, `FakeHandler.__init__`, `FakeHandler._send`
- `tests/acceptance/fb7c0b429362_matrix_checkpoints_and_git.py`: `check`
- `tests/acceptance/fbb13bb54ea5_ctrl_click_multi_select_agents_and_right_click_assign_selected_to_team.py`: `check`, `_read`
- `tests/acceptance/fbc31b989a72_rail_ring_stable_across_focus.py`: `_read_spa`, `_spa_tmp`, `check`, `function_body`
- `tests/acceptance/fc22eb2db4d0_inter_agent_security_every_handoff_is_authenticated_and_validated_and_a_failed_handoff_halts.py`: `check`
- `tests/acceptance/fc3584082d59_skill_trust.py`: `_repo`, `check`, `_mkskill`
- `tests/acceptance/fc7826204007_bundled_catalog.py`: `check`, `by_id`
- `tests/acceptance/fc9173549ffb_dreaming_live_runner_forge_cli_wiring_proposal_only_operator_memory.py`: `check`, `_src`, `_cli`
- `tests/acceptance/fca916a9d1e0_subjob_hierarchy.py`: `_read_deck`, `_read_spa`, `_spa_tmp`, `check`, `read`
- `tests/acceptance/fcc018ad8dd5_rail_actions.py`: `_read_spa`, `_spa_tmp`, `check`, `src`
- `tests/acceptance/fcc6cd81ea77_restart_survives_a_proxy_502_while_the_service_is_away.py`: `read`, `check`, `_between`, `_code`
- `tests/acceptance/fd0fe7f2bf26_diagnostics_carries_a_separate_compaction_metrics_block_with_same_basis_ratio_and_empty_state.py`: `check`, `_write`
- `tests/acceptance/fd6d501fd602_matrix_scaffold_verify.py`: `check`
- `tests/acceptance/fd74e187bfef_the_source_control_panel_refreshes_itself_when_a_branch_merge_lands.py`: `check`
- `tests/acceptance/fd76c3fd939b_deny_root_operator_tail.py`: `check`, `denied`, `open_`
- `tests/acceptance/fde2a0233cae_rail_fields.py`: `_read_spa`, `_spa_tmp`, `check`, `src`
- `tests/acceptance/fe0f1331d640_approval_fatigue.py`: `check`, `rec`
- `tests/acceptance/fe32740e830a_permit_shell_bypass.py`: `_read`, `check`
- `tests/acceptance/fe51f23141a1_docling_ingest.py`: `_read`, `check`
- `tests/acceptance/fe548b588e73_act_not_announce.py`: `check`, `fake_stream`
- `tests/acceptance/fe9ee5104483_optimizer_removal_witness.py`: `check`, `_live_rule`, `_spec`, `reply`
- `tests/acceptance/feca40a04972_eval_failure_buckets_classify_five_buckets_and_failed_only_rerun_merges_verdicts.py`: `check`, `runner`
- `tests/acceptance/fed3fec97d09_jag463_composer_tools.py`: `_read_spa`, `_spa_tmp`, `check`, `_read`
- `tests/acceptance/fedf90a0cd21_feedback_upgrades_applied_never_prose_only.py`: `check`, `read`
- `tests/acceptance/fee64d969fd9_the_discovery_contract_exposes_the_hard_deny_guards_before_the_call.py`: `check`
- `tests/acceptance/ff1a2f853914_ui_polish.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/ff1cdd70b401_job_create_refuses_a_placeholder_aim_with_the_exact_cause_and_caps_a_session_open_jobs_while_the_diagnostics_badge_refreshes_on_the_build_watch_tick.py`: `check`
- `tests/acceptance/ff2844e59052_ctx_rail_sync.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/ff4ff105fcbb_muse_roster_drops_full_price_spark_keeps_contributor_ember_and_the_model_picker_highlight_indexes_model_rows_only.py`: `check`, `read`
- `tests/acceptance/ff5babb8534b_rsi_recovery_gates.py`: `check`, `_cli`
- `tests/acceptance/ff705528acc9_shell_env_scrubbed.py`: `check`
- `tests/acceptance/ff9cbe33f8c5_harness_probe.py`: `check`, `tree_digest`, `_probe_dirs`, `_probe_session`, `fake_runner`, `dead_runner`, `throwing_runner`, `hollow_runner`
- `tests/acceptance/ffaa70b214f8_rules_cost_polish.py`: `_read_spa`, `_spa_tmp`, `check`
- `tests/acceptance/ffcf6b321075_git_cherry_pick_on_a_merge_commit_names_parents_and_accepts_mainline.py`: `check`, `git`
- `tests/acceptance/ffe106bf412f_knowledge_read_endpoint_and_session_forwarded_import.py`: `check`
- `tests/acceptance/ffef39d4246d_diagnostics_badge_explains_itself_a_since_when_stamp_per_issue_code_plus_a_remediation_verdict_manual_scheduled_exhausted_and_a_one_shot_escalation_event_when_self_healing_cannot_act.py`: `check`, `_read`
- `tests/acceptance/fffa47a430be_evolve_commit_refuses_gitignored_paths.py`: `check`
- `tests/acceptance/perf_multiagent_fixture.py`: `main`, `main.fake_chat`, `main.delayed_fast_start`
- `tests/home_tripwire/sitecustomize.py`: `_under_live_home`, `_block`, `_hook`
- `tests/live/v199_endpoint_sweep.py`: `rep`, `call`
- `tests/live/v200_concurrent_chat.py`: `rep`, `GET`, `POST`, `turn`
- `tests/live/v202_concurrent_stream.py`: `rep`, `GET`, `stream`
- `tests/live/v208_chaos_http.py`: `rep`, `call`, `health`, `raw_send`, `worker`
- `tests/live/v213_deck_live.py`: `rep`, `get`
- `tests/live/v216_planner_async.py`: `rep`, `graph`
- `tests/live/v217_restart_proof_dispatch.py`: `rep`, `free_port`, `_StubModel`, `_StubModel.log_message`, `_StubModel.do_POST`, `_http`, `_tool`, `_start`, `_marker_hits`, `_settle_hits`, `main`
- `tests/live/v218_one_entity_one_state_park.py`: `rep`, `free_port`, `_StubModel`, `_StubModel.log_message`, `_StubModel.do_POST`, `_http`, `_tool`, `_start`, `_data`, `_delivery_hits`, `_jobs`, `_sub`, `_state`, `main`
- `tests/properties/test_pure_logic.py`: `test_extract_json_property`, `test_extract_json_valid_dict`

**webui/assets** (48 files, 2480 symbols):

- `webui/assets/app.css`
- `webui/assets/build-vendor.sh`
- `webui/assets/console.css`
- `webui/assets/console.js`: `$`, `authQS`, `api`, `pad`, `clockUTC`, `hhmmss`, `esc`, `short`, `renderHeader`, `gaugeSVG`, `renderVitals`, `mem`, `_gn`, `_tasksChip`, `renderModels`, `renderSessions`, `layoutGraph`, `d`, `renderGraph`, `nodes`, `pushEvent`, `evSummary`, `cmdOutEl`, `cmdScroll`, `cmdClearCursor`, `cmdSys`, `cmdUser`, `cmdEnsureAI`, `cmdDelta`, `cmdTool`, `setCmdRunning`, `cmdSessionLabel`, `transmit`, `raw`, `adopt`, `endTurn`, `abortTurn`, `demoTransmit`, `wireConsole`, `demoStatus`, `w`, `wantDemo`, `enterOffline`, `enterDemo`, `exitDemo`, `loadStatus`, `loadModels`, `loadContext`, `loadGraph`, `loadSessions`, `connectFeed`, `requireToken`, `connect`, `renderAll`, `boot`, `n`, `stars`, `resize`, `frame`
- `webui/assets/dragsort.js`: `both`, `moveItem`, `next`, `orderByIds`, `pinned`, `clearMarks`, `itemOf`, `consumeClick`, `t`, `setTarget`, `sameGroup`, `measure`, `clearState`, `moveDrag`, `finishDrag`, `bind`, `begin`, `move`, `up`, `cancel`, `byId`
- `webui/assets/editor.js`: `TOKEN`, `SESSION`, `sessionQS`, `wrapOn`, `$id`, `authHeaders`, `jget`, `jpost`, `basename`, `sessId`, `tabsKey`, `esc`, `buildDock`, `_dockMove`, `z`, `_dockUp`, `_treeMove`, `_treeUp`, `_winUp`, `_gripUp`, `_vw`, `_dockMaxW`, `_gripDx`, `dx`, `_scale`, `_headerH`, `_bottomChromeH`, `applyResponsive`, `_dockWidth`, `sane`, `_setMode`, `_syncWinButtons`, `_applyFloatGeom`, `left`, `top`, `_clampFloat`, `_saveFloatPos`, `activeTab`, `setStatus`, `isCodeMode`, `syncActive`, `_treeStale`, `_sessionListing`, `loadTree`, `treeClear`, `setTreeMsg`, `treeRowNode`, `treeNewToggle`, `treeNewDir`, `name`, `renderTree`, `toggleDir`, `_dirName`, `collapseAll`, `_anyOpenDir`, `_paintFold`, `toggleAll`, `expandAll`, `activePath`, `syncTreeActive`, `_inWorkspace`, `renderTabs`, `persistTabs`, `showCode`, `renderEmpty`, `renderActive`, `done`, `url`, `colName`, `m`, `renderSheet`, `tabs`, `updateStatus`, `onDocUpdate`, `open`, `msg`, `viewer`, `activate`, `appConfirm`, `closeTab`, `closeAllTabs`, `showEmpty`, `save`, `revert`, `paintWrap`, `toggleWrap`, `toggleRender`, `_notifyLayout`, `_paintDockBtn`, `show`, `close`, `toggle`, `ensureOpen`, `onSessionChange`, `_syncRoot`, `restoreTabs`, `init`, `start`, `refresh`, `refreshAll`, `closePath`, `has`, `hideTreeMenu`, `showTreeMenu`, `mk`, `showTabMenu`, `_treeRow`, `_expandTo`, `revealInTree`, `fallbackCopy`, `copyPath`, `downloadPath`, `handleDrop`, `openTemp`, `openTempImage`
- `webui/assets/filetypes.js`: `extOf`, `viewerFor`, `langOf`, `langExt`
- `webui/assets/filtersort.css`
- `webui/assets/filtersort.js`: `naturalDir`, `groupNaturalDir`, `groupCmp`, `txt`, `num`, `load`, `get`, `save`, `esc`, `teamOptions`, `panelHtml`, `pageZoom`, `mount`, `dirty`, `gdirty`, `paint`, `fillTeams`, `commit`, `place`, `open`, `_tsEsc`, `_tsPhone`, `_tsClose`, `_tsPaint`, `_tsPlace`, `_tsOpen`, `_tsFilter`, `_tsPick`, `_tsMove`, `_tsOpenedByPointer`, `_tsEatOpeningClick`, `i`
- `webui/assets/fsfind.js`: `TOKEN`, `SESSION`, `findPaths`, `bindSearch`, `renderRow`, `paint`, `run`
- `webui/assets/make-icons.py`: `_runner_mask`, `_runner_mask.t`, `_gradient`, `make`
- `webui/assets/market.js`: `el`, `esc`, `toast`, `shortDigest`, `installedIds`, `originBadge`, `collapsed`, `persistCollapsed`, `sourceBreakdown`, `ageText`, `paintSources`, `s`, `sectionHtml`, `count`, `localSection`, `shortHome`, `localCard`, `members`, `ignored`, `card`, `infoBtn`, `manageRow`, `memberBits`, `offTip`, `render`, `why`, `onlineCard`, `onlineKindMatches`, `renderChips`, `on`, `renderSources`, `setTabs`, `load`, `page`, `remoteSearch`, `install`, `importLocal`, `importRemote`, `remove`, `_httpUrl`, `_hostOf`, `_itemById`, `_row`, `_serverLine`, `_srcBlock`, `closeDetail`, `openDetail`, `wire`, `toggleManage`, `reload`, `syncSource`, `source`
- `webui/assets/viewer.js`: `clear`, `show`
- `webui/assets/app/01-core.js`: `_attr`, `esc`, `_showJobDetail`, `_showJobThread`, `_openAgentRef`, `_refMenu`, `declaration`, `$`, `_inspVisible`, `uiIcon`, `iconHTML`, `skillGlyph`, `numField`, `_todoid`, `own`, `_nodeJob`, `_nodeSub`, `_fullJ`, `_nodeIds`, `chip`, `_wireJobChips`, `_linkJobs`, `_emitText`, `_linkJobsIn`, `_jobNotice`, `of`, `_sameFact`, `approvalChangeText`, `dl`, `add`, `approvalCardParts`, `approvalCardHTML`, `more`, `costRoleBlockHTML`, `money`, `models`, `setTOKEN`, `setCurAns`, `setCurJob`, `setCurThink`, `setFeedSince`, `setSessionId`
- `webui/assets/app/02-chat-todos.js`: `_turnGroupKids`, `_turnGroupClose`, `_turnGroupMeta`, `_turnGroupPaint`, `_logParent`, `_turnGroupNew`, `_turnGroupAppend`, `_turnGroupAppendWithTurn`, `_shortTok`, `_cmpStr`, `_headGroup`, `_headGroupClose`, `loadThreadTitles`, `_normTxt`, `_turnGroupReqText`, `applyThreadTitles`, `byReq`, `lg`, `turnLedger`, `rewindTurnGroup`, `st`, `rf`, `nameThreads`, `_scope`, `_nodeById`, `_queueHistoryGraphEvent`, `_flushHistoryGraphEvents`, `_atNode`, `_openSection`, `_isSeqWork`, `_seqKindLabel`, `_seqLabel`, `_seqPaint`, `_seqAppend`, `_placeWork`, `MOVES`, `src`, `_logAppend`, `_latestSection`, `_alignChatNodeTop`, `_alignElTop`, `_findLastIn`, `_openSessionAt`, `_xlinkBtn`, `_whoLink`, `_scrollToNode`, `_updateNowBar`, `nodes`, `_allSeqs`, `_allTodos`, `_allGroups`, `_groupCycleMap`, `_groupCycleState`, `_saveGroupCycleState`, `_allTurnHeads`, `_applyGroupCycle`, `_restoreGroupCycle`, `toggleGroups`, `next`, `toggleThoughts`, `_updateTreeTools`, `_setRailBadge`, `_railOpenInsp`, `openChanges`, `openApprovals`, `openApprovalSettings`, `tick`, `_railToggleInsp`, `_setActiveNodeId`, `_setActiveScope`, `_setChatNodes`, `_setChatData`, `_setChatSections`, `_setTurnGroup`, `_setTurnN`, `_setTurnNBase`, `_setNowLast`, `_setSysInjectEl`, `setCursorEl`
- `webui/assets/app/03-pwa.js`: `tokenState`, `stripTokenParam`, `ensureToken`, `askServerToken`, `_firstRunClose`, `_firstRunOpen`, `finish`, `showStep2`, `firstRunSetup`, `authQS`, `authHeaders`, `_shellAlive`, `_shellRecover`, `setupPWA`, `update`, `_healWaiting`, `_nearBottom`, `updateJump`, `show`, `scroll`, `_jumpLogToBottom`, `_pin`, `_pinLogBottom`, `_userMsgs`, `buildDotRail`, `txt`, `_dotRailCur`, `copyText`, `copyBtn`, `done`, `fallbackCopy`, `itemCopyBtn`, `copyRulesPath`, `_dateSpan`, `_stampWho`, `who`, `sees`, `_place`, `_hnoteText`, `_retryTurn`, `_setStick`
- `webui/assets/app/04-toolcards.js`: `_baseName`, `_hostOf`, `_argsObj`, `_toolArgsText`, `_toolUI`, `_toolNameHTML`, `_toolClass`, `_turnStart`, `_turnBegin`, `_setTurnOrigin`, `_turnRebase`, `_turnClockHold`, `_turnClockRelease`, `_turnClockDrop`, `_turnHeadPing`, `_turnKids`, `_markSayWork`, `_takeSayWork`, `_turnTallyText`, `_turnPaint`, `_turnBump`, `_turnEnd`, `_turnAddPayload`, `_fav`, `ch`, `_webBody`, `_sourcesRows`, `_sourcesEl`, `_attachSources`, `_resolveCitations`, `_wireToolName`, `_editRef`, `_fillEditStat`, `_subBind`, `_subEnsure`, `_subGroup`, `_subBump`, `_subStatus`, `_subFailLine`, `_subDone`, `then`, `_subProse`, `_proseFold`, `_subRunRecord`, `_subReplay`, `cn`, `ca`, `aa`, `ce`, `gsid`, `se`, `_subNest`, `_subTrace`, `trace`, `_subCall`, `_subResult`, `_subOutput`, `_isChildFrame`, `args`, `_jobSheet`, `rec`, `val`, `line`, `_jobSheetInto`, `_refreshJobSheet`, `_refTool`, `toolCard`, `toggleTool`, `updateToolCard`, `_scope`, `liveToolOutput`, `tool`, `toolBeat`, `_tidyThink`, `t`, `ensureThink`, `ensureAnswer`, `endStream`, `_chatScrollMap`, `_saveChatScrollState`, `_chatScrollState`, `_restoreChatScrollState`, `_settle`, `_forgetChatScrollState`, `_pruneChatScrollState`, `_draftMap`, `_draftSave`, `_draftSaveSoon`, `_draftFlush`, `_draftClear`, `_draftRestore`, `_draftSwap`, `_pruneDraftState`, `_todoOpenMap`, `_todoOpenState`, `_saveTodoOpenState`, `_forgetTodoOpenState`, `_pruneTodoOpenState`, `_restoreTodoOpenState`, `_setCiteIndex`, `_setHistoryReplaySession`, `_bumpHistorySeq`, `_setTurnCards`, `_setTurnCounts`, `_setTurnElapsed`, `_setTurnHeadEl`, `_setTurnT0`, `_setTurnTimer`
- `webui/assets/app/05-transcript.js`: `_pendingUserAdd`, `_pendingDrop`, `_userBubblesText`, `_userBubblePresent`, `_reconcilePendingUser`, `_turnDurLabel`, `_turnTokLabel`, `_turnFoot`, `meta`, `dur`, `iters`, `steps`, `toks`, `goalTurn`, `_goalVerdictRow`, `miss`, `_applyFinalReply`, `_resetChatTree`, `_nodeDepth`, `n`, `_whyOf`, `hasEv`, `g`, `ev`, `_paintNode`, `_mkSection`, `chatNodeAdd`, `chatNodeUpdate`, `_repaintChatNodes`, `_harnessScope`, `harnessInject`, `harnessDrop`, `renderThink`, `hitlCard`, `open`, `_paint`, `_select`, `_build`, `other`, `note`, `_opts`, `_writeThink`, `flushThink`, `pushThink`, `_qKey`, `_q`, `k`, `_qSave`, `enqueueMsg`, `steerNow`, `_qNorm`, `_attMark`, `v`, `renderQueue`, `editQueued`, `steerQueued`, `flushQueue`, `_attachSwap`, `_attachmentPending`, `_syncAttachmentBusyUI`, `_setAttachmentBusy`, `_attPath`, `_renderAttach`, `addAttachment`, `_attachBlock`, `_setAttachments`
- `webui/assets/app/06-composer.js`: `copyText`, `_copyFallback`, `toast`, `_uploadFile`, `attachFiles`, `togglePlus`, `_plusAction`, `SparkEditorToggle`, `toggleMore`, `openPick`, `closePick`, `_renderPick`, `_pickRemoteRun`, `items`, `_pickFilter`, `q`, `_pickKey`, `openFsPicker`, `pickNewDirToggle`, `pickCreateDir`, `sid`, `_seedSlashToken`, `caret`, `sep`, `openSkillMenu`, `done`, `openPluginMenu`, `openTextModal`, `closeTextModal`, `confirmTextModal`, `v`, `_setSlashPluginOnly`, `_setSlashPluginsOnly`, `_setSlashSkillsOnly`
- `webui/assets/app/07-voice.js`: `_micPaint`, `_sttLang`, `_sttLangHeader`, `_sttRecLang`, `voiceTlsOrigin`, `voiceSecureUrl`, `voiceHttpsReachable`, `voiceUpgrade`, `voiceHelp`, `_tlsPort`, `closeVoiceHelp`, `_recSilenceStop`, `names`, `_abortDictation`, `_sttFallback`, `against`, `owns`, `_sttFallbackStopCapture`, `_sttFallbackStop`, `micToggle`, `_bump`, `_localSttPreferred`, `_langPaint`, `_langSet`, `_langToggle`, `_speakPaint`, `_speakInit`, `_speakText`, `_ttsAudio`, `_ttsUnlock`, `_stopSpeaking`, `_speakLastAnswer`, `_liveBtn`, `_livePaint`, `_liveRms`, `was`, `_encodeWav`, `str`, `_liveStart`, `is`, `_liveStop`, `_liveFrame`, `_liveTurnRunning`, `_liveFinishUtterance`, `text`, `_holdCancel`, `_bumpSendEpoch`
- `webui/assets/app/08-slash-send.js`: `dispatchThread`, `_rawUrl`, `_openAttachment`, `_attachmentChips`, `p`, `_splitAttBlock`, `_bindAttachmentChips`, `go`, `_indexSlash`, `_applyUserCommands`, `ok`, `loadUserCommands`, `_slashEntry`, `_expandUserCommand`, `rest`, `_echoUiCommand`, `_applySlashCatalog`, `loadSlashCatalog`, `_slashCmdHits`, `send`, `raw`, `_docAsk`, `_ownSkill`, `_attSnap`, `_disp`, `live`, `adopt`, `end`, `wire`, `_fallbackStream`, `_postStart`, `_pendingSubCall`, `_bindRenderStream`, `clean`, `api`, `_why`
- `webui/assets/app/09-sessions.js`: `_loadSessionPanels`, `selectSession`, `loadSidebarOrder`, `_sidebarOrdered`, `_announceSidebarOrder`, `_persistSidebarOrder`, `_sessGroupBy`, `_setSessGroupBy`, `_projKeyOf`, `_isScratchWs`, `_projNameOf`, `_projDisplay`, `clash`, `_projOrderLoad`, `_projOrderSave`, `_projSessOrderLoad`, `_projSessOrderSave`, `_paintSessView`, `_bindSidebarDrag`, `_agentNum`, `loadAgents`, `_isSystemSess`, `_systemPinnedIds`, `_pinned`, `_togglePin`, `closeSessMenu`, `_wireSessMenuClose`, `openSessMenu`, `relBtn`, `_mr`, `rep`, `_showTeamInOrganigram`, `lead`, `openTeamMenu`, `n`, `openProjMenu`, `ws`, `_teamBulk`, `_bulkResult`, `bad`, `_noTeamBulk`, `_openGroups`, `_setOpenGroups`, `_paintGroupOpen`, `_rememberGroupOpen`, `_sessMarkActive`, `_toggleGroup`, `_setAllGroups`, `_applyRailLevel`, `_openAllGroupsFirstRun`, `keys`, `_railLevelReset`, `_railLevelStep`, `_railLevelNextLabel`, `_orgRankMap`, `_orgById`, `_orgChildren`, `_orgInfo`, `_orgFoldKey`, `_orgCollapsed`, `prefix`, `_orgSetCollapsed`, `_toggleOrgBoss`, `anc`, `_ctxLvl`, `_ringCircles`, `_ctxRingHtml`, `pct`, `_setCmpRing`, `_repaintCtx`, `_closeCtxPop`, `_ctxCardHTML`, `_ctxPopover`, `r`, `_sessAgeText`, `_sessRowEl`, `jid`, `roleTip`, `voidMark`, `sessionErrorCard`, `_sessionsLoadingCard`, `_sessionsLoadFailed`, `_sessionsLoadRecovered`, `loadSessions`, `_loadSessionsOnce`, `q`, `visible`, `_ord`, `_sysFirst`, `_cmpTxt`, `_sessSort`, `_stored`, `_pstoredFor`, `_setCtxDisplay`, `_setCtxPct`, `_setForceExpandActive`
- `webui/assets/app/10-session-actions.js`: `newSession`, `closeNewSess`, `newSessionIn`, `openRewindDlg`, `marks`, `closeRewindDlg`, `loadCheckpoints`, `cps`, `cpCreate`, `cpRollback`, `cpDelete`, `cpPrune`, `doRewind`, `todoTxt`, `rewindToTodo`, `createSession`, `createNewSession`, `would`, `newChat`, `hideThread`, `showThread`, `resetChat`, `_row`, `_bindDirSearch`, `_browserRow`, `openDirPicker`, `closeDirPicker`, `loadDirs`, `sid`, `dirUp`, `dirNewToggle`, `createDir`, `pickCurrentDir`, `loadOlderHistory`, `reloadChat`, `_paintHistoryStart`, `loadHistory`, `_stale`, `nodes`, `_lt`, `_nid`, `_abs`, `nMsgs`, `_tsAt`, `ak`, `_gvDetail`
- `webui/assets/app/11-context-costs.js`: `splitThinkTail`, `ctxNa`, `loadRole`, `loadRulesPanel`, `_nm`, `_rulesRefRow`, `dirs`, `_rulesRow`, `markRuleDirty`, `saveRuleSource`, `restoreRoleDefault`, `loadCtx`, `pct`, `_pendingCtxItems`, `_renderPendingCtxItems`, `loadCtxItems`, `_fmtTok`, `_tokSpan`, `_shortLabel`, `_ctxDonut`, `_ctxEmptyState`, `renderCtxItems`, `_bkeys`, `cacheSpan`, `memSpan`, `head`, `base`, `n`, `webUrls`, `listBar`, `_usd`, `_shortModel`, `_costRole`, `_hhmmss`, `_isum`, `_base`, `_costCallsHtml`, `latTxt`, `costTxt`, `_costRunHtml`, `renderCosts`, `in`, `loadCosts`, `resetCosts`, `ctxPreview`, `kv`, `_scheduleCostRender`, `costLive`, `cloud`, `_setCtxHost`
- `webui/assets/app/12-settings.js`: `_gateValue`, `gateSync`, `authored`, `gateEnroll`, `_gateOwner`, `_autoSaveBtn`, `call`, `_autoSaveChip`, `_autoSaveTarget`, `_scheduleAutoSave`, `_cfgFileHasDraft`, `_cfgFileDirty`, `_syncConfigFileSaveState`, `_cfgOverlayOverridden`, `_cfgOverlayBanner`, `names`, `ov`, `_cfgOpenOverlay`, `loadConfigFiles`, `loadConfigFile`, `reloadConfigFile`, `saveConfigFile`, `_settingsSectionHost`, `host`, `loadSettingsForms`, `_setSectionValues`, `_compactionComboError`, `_secComboError`, `_syncSectionDirty`, `_settingsFileLinks`, `_setSectionEl`, `files`, `_setRoutingFields`, `g`, `_setFieldEl`, `opts`, `_setRowEl`, `sync`, `_setReadField`, `sep`, `saveSettingsSection`, `compactNow`, `_sz`
- `webui/assets/app/13-plan-goal.js`: `loadPlan`, `dedupePlan`, `planGoal`, `goalForget`, `goalVisible`, `goalVerdictOk`, `renderGoal`, `renderGoalVerdict`, `goalVerdictToggle`, `goalVerdictClose`, `loadGoal`, `_docPendingCard`, `_renderDocCard`, `files`, `_docFailCard`, `_runDocCommand`, `ctl`, `_docBarForget`, `loadDocBar`, `a`, `docOpen`, `docApprove`, `docImplement`, `docReject`, `docUnlock`, `goalAct`, `goalToggle`, `_gbPlaceDropup`, `goalMenuToggle`, `goalMenuClose`, `goalVerify`, `goalEdit`, `goalEditCancel`, `goalEditSave`, `goalDelete`, `listRunId`, `countNodes`, `planSummary`, `setRun`, `loadGraph`, `_applyChatGraphEvent`, `_applyGraphPanelEvent`, `i`, `applyGraphEvent`, `planNodes`, `cur`, `_planTitle`, `_chatPlanNodes`, `_renderChatGraph`, `renderTaskList`, `curP`, `_taskGo`, `_taskNotSelectable`, `renderGraph`, `just`, `_curP`, `_older`, `_staleGoal`, `p`, `_op`, `n`, `dropPlan`, `dropAllOldPlans`, `old`, `_closeTodoCtx`, `_todoCtx`, `_closeTodoPeek`, `_todoPeek`, `_evN`, `_refs`, `_claims`, `_longPress`, `clear`, `_planRing`, `_showInConstellation`, `sid`, `_showAgentInOrganigram`, `showConstellation`, `_nodes`, `_focusPlanNode`, `go`, `esc_`, `showNodeDetail`, `ev`, `items`, `_showJobThread`, `row`, `who`, `todos`, `_wto`, `comments`, `products`, `shape`, `_jobTipText`, `cut`, `_fillJobTip`, `_jobTipHover`, `_showJobDetail`, `team`, `s`, `_jobFocusSession`, `sub`, `_showJobInControl`, `_refLabel`, `_refMenu`, `_openAgentRef`, `graphNodeAction`, `addTask`, `replanGraph`, `_commandTarget`, `clearSession`, `resetPlan`, `_setGoalVerdictOpen`, `setCurRunId`, `setGraph`
- `webui/assets/app/14-models-approvals.js`: `currentModel`, `_modelShort`, `rest`, `_modelKnown`, `_modelVision`, `_visionModelHint`, `_fallbackModel`, `_ensureAvailableModel`, `modelLabel`, `override`, `loadModels`, `loadCompactionRef`, `chooseCompactionModel`, `useDefaultModel`, `renderModelMenu`, `box`, `query`, `ovr`, `paintModelHi`, `modelKey`, `pick`, `chooseModel`, `closeModelMenuHost`, `openModelMenu`, `m`, `loadStatus`, `_apprIsTouch`, `_paintApprPill`, `_apprTouchToggle`, `_bindApprPillTouch`, `loadApprPill`, `_paintRemainsPill`, `loadRemainsPill`, `x`, `toggleRemainsLoop`, `y`, `openIssueTemplate`, `loadHome`, `applyHomeProgress`, `homeMove`, `path`, `homeRestart`, `homeBackup`, `_placeBrandMenu`, `toggleBrandMenu`, `closeBrandMenu`, `_infoModal`, `close`, `_kvRows`, `_liveTurnsCount`, `restartLongrun`, `reloadInterface`, `copyDiagnostics`, `openAbout`, `openChangelog`, `_n`, `openSessionStatus`, `pct`, `openContextDetails`, `restartService`, `_bootOf`, `_why`, `_tk`, `_serviceBack`, `_poll`, `loadApprovals`, `of`, `is`, `implBtn`, `decide`, `showApprovalsInbox`, `approvalsClear`, `approvalCard`, `planIncomplete`, `items`, `planContinuing`, `stopLabel`, `taskTree`, `list`, `p`, `one`, `deps`, `_evN`, `_refs`, `_claims`, `walk`, `decideImproveProposal`, `_impStatus`, `_settleProposalCards`, `improveCard`, `settle`, `_impAbs`, `_impFileLink`, `_impBindLinks`, `_impDay`, `_impByDay`, `_impSection`, `runImprovementReview`, `applyImprovementReview`, `clearDecidedProposals`, `loadHarnessCycle`, `opt`, `dom`, `n`, `gk`, `runHarnessDryRun`, `harnessEvidenceText`, `draftAct`, `res`, `draftRepairsNow`, `r`, `w`, `repairMarkFixed`, `discardDraft`, `loadImprovement`, `pend`, `staleProps`, `kinds`, `body`, `_fadd`, `mk`, `who`, `ev`, `fix`, `decided`, `wrote`, `_setCompactRef`, `_setSessList`
- `webui/assets/app/15-feed.js`: `_userAttachmentsPresent`, `paths`, `setNaming`, `_namingBtn`, `_loadUnread`, `_saveUnread`, `setRunning`, `reconcileRunning`, `_cbPaint`, `_statusBarShow`, `compactBarShow`, `compactBarClear`, `_actFmt`, `_actSummary`, `_actIsWait`, `_actWaitLabel`, `_actIsStuck`, `_actText`, `_actTick`, `_actPaint`, `_actSet`, `_actProgress`, `_actIdle`, `_actClear`, `_actSeed`, `compactionBegin`, `compactionEnd`, `compactionActive`, `composerBusy`, `composerDraft`, `sendOrStop`, `refreshSendBtn`, `mode`, `markDone`, `clearDone`, `updateDoneTitle`, `showDoneToast`, `_runsData`, `renderRuns`, `_runsRow`, `ag`, `_axnm`, `_renderRunsBody`, `section`, `_placeRunsPanel`, `openRunsPanel`, `closeRunsPanel`, `toggleRunsPanel`, `_wireRunsPanel`, `_resumeIdFor`, `attachTurn`, `live`, `end`, `_resumeTurnFromFeed`, `info`, `attachIfRunning`, `reconcileTurn`, `settleLostStream`, `reconcileAllTurns`, `_settleStoppedTurn`, `_watchStopSettled`, `stopRun`, `_turnChannel`, `_adoptTurnChannel`, `_dispatchTurnEvent`, `_syncModelOnDone`, `_rebuildOnFeedDone`, `_clearRepaintRun`, `_repaintClearedSession`, `_feedReplay`, `_resyncDurable`, `loadRunning`, `mkRow`, `_isOrbitFrame`, `_orbitFeedBroadcast`, `_bridgeOrbitFeed`, `_startBuildWatch`, `_check`, `_installDiagOnFocus`, `_renderGoalVerdict`, `ok`, `_goalVerdictFoot`, `connectFeed`, `_qs`, `clean`, `missing`, `miss`, `_sz`, `n`, `loadCtxSoon`, `_setTabbarActive`, `_closeDrawers`, `openTab`, `closeAside`, `_setCtxOver`
- `webui/assets/app/16-tools-panels.js`: `uiDialog`, `uiAsk`, `uiConfirm`, `confirmDelete`, `json_pre`, `scheduleApprovalSave`, `revision`, `save`, `uninstallMatrixTool`, `_toolSearchScore`, `renderTools`, `tools`, `pol`, `mk`, `mx`, `pathRow`, `sbc`, `probe`, `eff`, `_nat`, `_fp`, `names`, `_applyToolsFilter`, `_toolAdvanced`, `t`, `ta`, `renderPermissions`, `cov`, `ev`, `list`, `recover`, `nNever`, `nUn`, `reload`, `renderSelf`, `pick`, `renderProviders`, `provs`, `models`, `renderMcpCatalog`, `mcpPresetSnippet`, `s`, `mcpOpenSnippet`, `mcpPrefill`, `mcpAddPreset`, `openMcpFile`, `loadMcpClients`, `_from`, `editMcp`, `removeMcpClient`, `testMcpClient`, `reloadMcp`, `mcpClientsToJson`, `mcpJsonSpec`, `openMcpJson`, `closeMcpJson`, `copyMcpJson`, `applyMcpJson`, `servers`, `_skillsStale`, `_skillSearchScore`, `extra`, `_rankSkills`, `renderSkills`, `_no`, `_nd`, `section`, `open`, `loadSkills`, `openSkillInEditor`, `installSkillZip`, `reloadProviders`, `loadProviders`, `editProvider`, `loadHooksLive`, `loadRuntime`, `r`, `saveRuntime`, `loadVerifier`, `v`, `saveVerifier`, `paths`, `loadBudget`, `b`, `saveBudget`, `loadBestofn`, `saveBestofn`, `loadGoalVerify`, `x`, `saveGoalVerify`, `loadTurnVerify`, `saveTurnVerify`, `loadDifficulty`, `saveDifficulty`, `loadSelfevolve`, `saveSelfevolve`, `loadReasoning`, `saveReasoning`, `saveProvider`, `_provTestText`, `_llmTestBtn`, `_probeVerdict`, `_modelTestText`, `initLlmTestBtns`, `_saveProviderDraft`, `_restoreProviderDraft`, `_keyDescriptions`, `_keyAuthMessage`, `showNewKey`, `loadKeys`, `addCustomKey`, `setKey`, `revealKey`, `copyKeyValue`, `openRule`, `openRulesDir`, `_rulesProjectRows`, `base`, `loadRules`, `_dirs`, `_frows`, `saveRules`, `setWorkspace`, `_afterWorkspaceChange`, `_paintSlashHi`, `_placeSlashMenu`, `z`, `topLimit`, `avail`, `_slashPluginHits`, `_slashPluginById`, `_openPluginMenu`, `caret`, `skillsAutocomplete`, `_apply`, `pos`, `cmds`, `addRow`, `addSection`, `_setSlashHi`
- `webui/assets/app/17-settings-window.js`: `renderThemeGrid`, `applyTheme`, `applyBold`, `scheduleDiagnosticsRefresh`, `_diagBadgeIcon`, `_ageLabel`, `renderDiagnostics`, `counts`, `countLabel`, `loadDiagnostics`, `_healthDot`, `runHealthChecks`, `loadHealth`, `renderHealth`, `llm`, `setSum`, `errCount`, `warnCount`, `_whArgs`, `loadWebhooks`, `hooks`, `lim`, `webhookEdit`, `saveWebhook`, `_showWebhookSecret`, `copyWebhookSecret`, `webhookToggle`, `webhookRotate`, `webhookDelete`, `webhookDeliveries`, `rows`, `settingsWin`, `_paintKbSessionBtn`, `panelLabel`, `gotoSubagents`, `gotoOrchestrate`, `settingsCategory`, `buildSettingsWin`, `owns`, `_applySettingsGeom`, `loadCommandsPanel`, `saveCommand`, `name`, `deleteCommand`, `loadChannelsPanel`, `tgSetup`, `tgPair`, `tgPost`, `loadConnectorsPanel`, `keys`, `installConnector`, `testConnector`, `openSettings`, `closeSettings`, `toggleSettings`, `_clampBox`, `dragify`, `binds`, `up`, `_winRestore`, `resizify`, `_roleModelSel`, `_roleModelOut`, `saveRoleModel`, `saveCompactionModel`, `saveRoleFallbacks`, `saveArchitectModel`, `_providersCollapsed`, `_applyProvidersCollapsed`, `toggleProvidersCard`, `loadRouting`, `roles`, `list`, `fb`, `grow`, `loadGenSurfaces`, `genSurface`, `_automateAllowed`, `_generateAllowed`, `_genState`, `_genApply`, `runGenerate`, `_fail`, `genBar`, `field`, `_name`, `_syncName`, `mountSparkle`, `el`, `before`, `makeAutomateWidget`, `trigger`, `instruction`, `nw`, `mountStaticSparkles`, `loadBlackboard`, `bbPost`, `content`, `tags`, `bbDeleteEntry`, `bbClearAll`, `runSwarm`, `goal`, `loadSubagents`, `_opts`, `subDraftAgent`, `subRoleBrief`, `subRoleTrigger`, `subRenderRoles`, `base`, `scope`, `_writeScope`, `_parseTools`, `subAddRole`, `subSaveSoon`, `settingsSyncFromBackend`, `w`, `w2`, `subagentsSyncFromBackend`, `saveSubagents`, `moveSettingsCats`
- `webui/assets/app/18-inspector.js`: `_inspSecOf`, `_inspLabel`, `t`, `_inspJumpBoxes`, `_buildInspJump`, `_inspJumpToggle`, `_paintInspJump`, `_paintRailObjects`, `toggleInsp`, `_csIsOpen`, `_csSec`, `_csPaint`, `n`, `_goalStatusText`, `_taskStatusText`, `_filesStatusText`, `_bgStatusText`, `_csLabel`, `_csReturn`, `_csOpen`, `_bgJobsSignature`, `_loadBgJobs`, `_bgPollStart`, `_queueReconcile`, `_bgPollStop`, `_updateBgPanel`, `job`, `_renderBgPanel`, `_setAllInspector`, `loadGenAITrace`, `g`, `v`, `_loadInspector`, `key`, `focusInsp`, `restoreInspector`, `_inspList`, `_inspSections`, `_applyInspOrder`, `_initInspectorChrome`, `clear`, `row`, `onUp`, `openPanel`, `_cbQS`, `_setCbBuildBusy`, `_applyCodebaseEvent`, `_ago`, `cbStatus`, `cbFiles`, `cbBuild`, `cbSearch`, `cbClear`, `cbUseDefaultWorkspace`
- `webui/assets/app/19-knowledge-docs.js`: `loadIndexCfg`, `cfg`, `emRefresh`, `price`, `emSetActive`, `emTest`, `loadRerankModel`, `rows`, `sec`, `saveRerankModel`, `rerankTest`, `emCosts`, `emCostsClear`, `emExportCsv`, `u`, `_kbNb`, `kbStatus`, `kbLoadNotebooks`, `kbSelect`, `kbLoadSessions`, `owner`, `_kbSyncCurrent`, `openSessionNotebook`, `_kbErr`, `msg`, `kbCreateNotebook`, `kbRenameNotebook`, `kbRenameInline`, `finish`, `kbDeleteNotebook`, `_plural`, `nextApprovalKind`, `approvalColor`, `_chunkSpan`, `_kbSourceRow`, `_kbOpenRef`, `_kbWireSources`, `kbLoadSources`, `kbAddSource`, `kbRemoveSource`, `kbReembed`, `kbFiles`, `kbRefresh`, `kbResearchMode`, `kbResearchGo`, `kbDiscover`, `kbImport`, `kbSearch`, `_kbOpenChunk`, `el_anchor`, `kbClear`, `researchModelLs`, `researchSetActive`, `fired`, `kbStartResearch`, `append`, `emAddModel`, `label`, `emRemoveModel`, `emRenderList`, `esc`, `_fmtSize`, `openFile`, `saveFile`, `_artIcon`, `_artPickWorkspace`, `_artFolderName`, `loadArtifacts`, `_artMatches`, `_artSessPaint`, `_artWireScopeLinks`, `go`, `renderArtifacts`, `_pvExt`, `_pvIsPdf`, `_pvIsHtml`, `_pvIsMd`, `_pvIsStruct`, `_pvIsXmlTree`, `_pvIsText`, `_pvMediaKind`, `_pvHasPoster`, `_pvRel`, `_pvCopy`, `_pvKind`, `_pvViewsFor`, `_pvPaintViews`, `_pvSizePaint`, `_pvToggleSize`, `openPreview`, `closePreview`, `renderPreview`, `_pvRead`, `_pvCut`, `_pvRenderHtml`, `_pvRenderMd`, `_pvRenderText`, `_pvTreeHead`, `_pvTreeInto`, `_pvRenderStruct`, `_pvXmlNode`, `_pvXmlInto`, `_pvRenderXmlTree`, `_pvCsvRows`, `_pvColName`, `_pvSheetTable`, `_pvRenderCsv`, `_pvRenderSheet`, `_pvSlideFit`, `_pvSlidePaint`, `fit`, `_pvLoadSlides`, `_pvRenderSlides`, `_pvRenderOutline`, `list`, `_uiZoom`, `_placeMenu`, `_pvMenuItems`, `closePvMenu`, `openPvMenu`, `_openCtx`, `openFileCtx`, `_setOpenFile`
- `webui/assets/app/20-git.js`: `_sessOfAgentLabel`, `_wireObjectContextMenu`, `ds`, `aid`, `jid`, `_artObserveThumbs`, `_artThumbFill`, `_artThumbHtml`, `_artThumbDrop`, `_artIfOpen`, `_wireArtifacts`, `_short`, `_attr`, `_toolFilePath`, `_editLine`, `_editsDelta`, `de`, `action`, `editsChip`, `_settleEditChip`, `refreshEdits`, `delta`, `loadEdits`, `_renderEditsList`, `files`, `kindChip`, `d`, `_diffRowsHtml`, `html`, `_openDiffView`, `showDiff`, `_buildDiffMap`, `flush`, `stableThumbHeight`, `sync`, `closeDiff`, `_gitSession`, `_gitLiveKey`, `_gitLivePush`, `_gitLiveSave`, `_gitLiveApply`, `_gitLiveRestore`, `_gitRunWhen`, `_gitLiveFilterDeleted`, `_gitLiveHydrate`, `pick`, `_gitLiveClear`, `repo`, `_gitRunDelete`, `_gitRunsClearFailed`, `before`, `_gitMsgKey`, `root`, `_gitDraft`, `_gitMergeRefresh`, `_gitOpen`, `_gitPanel`, `_gitMount`, `gitExpand`, `_gitRepo`, `_gitRepoKey`, `_gitSelKey`, `_gitForget`, `_gitForgetSession`, `_gitInWs`, `_gitSel`, `_gitGroup`, `_gitSetSel`, `paths`, `_gitSetRepo`, `_gitGraphKey`, `_gitHiddenAll`, `_gitHidden`, `_gitSetHidden`, `names`, `_gitHideRef`, `_gitUnhide`, `_gitHideRemotes`, `commits`, `_gitGraphCommits`, `refs`, `_gitMode`, `_gitSetMode`, `_gitCycleMode`, `_gitOneLine`, `_gitSetOneLine`, `_gitToggleOneLine`, `_gitPaintOneLine`, `_gitGraphBar`, `_gitToggleRepo`, `_gitQFor`, `_gitCmpTarget`, `_gitCmpSame`, `_gitCmpLabel`, `gitPickCompare`, `gitPickBranchCompare`, `items`, `_gitQ`, `_gitCmpRefs`, `_gitCmpRefHas`, `_gitCmpRefToggle`, `gitCompareRefs`, `np`, `gitCompareAI`, `n`, `gitRepoMultiCompareMenu`, `branches`, `_gitMsel`, `_gitMselHas`, `_gitMselClear`, `_gitRowsOf`, `_gitSelClick`, `_gitReviewKey`, `s`, `_gitReviewRestore`, `_gitReviewPersist`, `_gitReviewItems`, `_gitReviewOrder`, `_gitReviewCounts`, `gitReviewWorking`, `gitReviewSelection`, `gitReviewOrient`, `shas`, `placed`, `gitReviewInRepo`, `_gitReviewToggleView`, `_gitReviewToggleExclude`, `_gitReviewGroupToggle`, `c`, `_gitReviewMarkAll`, `_gitReviewOpen`, `_gitReviewNav`, `j`, `_gitReviewSummary`, `_gitReviewMsgs`, `_gitClampReviewModelHost`, `_gitPickReviewModel`, `gitReviewAI`, `gitCopySelection`, `_gitReviewBrief`, `_gitReviewSave`, `_gitAddressFindings`, `_gitVisibleFindings`, `_gitFindingHtml`, `_gitReviewGroups`, `_gitReviewChecksHtml`, `_gitReviewFileRow`, `_gitReviewCommitHtml`, `_gitReviewPlanHtml`, `rows`, `nf`, `_gitReviewViewHtml`, `msgs`, `groups`, `_gitBody`, `loadGit`, `syncTag`, `_gitGraphSignature`, `_gitConflictSignature`, `_gitGraphBody`, `_gitGraphAutoStart`, `_gitMergePagedLog`, `old`, `fresh`, `_gitGraphAutoTick`, `g`, `_gitUpdateGraphBody`, `graphGroups`, `multi`, `gitLoadMore`, `drawn`, `page`, `_gitSecHtml`, `_gitChip`, `_gitIcon`, `_gitRow`, `stat`, `_gitRepoAddHtml`, `_gitWorktreeMenuHtml`, `_gitRepoCmpHtml`, `gitRepoCompareMenu`, `_gitCompareRefsHtml`, `_gitCompareHtml`, `_gitRepoRowHtml`, `ab`, `so`, `_gitReposHtml`, `_gitGroupHtml`, `syncCount`, `syncBtn`, `_gitConflictHtml`, `h`, `_gitDisclosure`, `_gitFilesHtml`, `_gitRender`, `_gitScroller`, `_hit`, `_gitHue`, `_gitRefName`, `_gitRefLabel`, `_gitRefRemote`, `_gitRefRemoteOnly`, `_gitRefBranch`, `_gitLanes`, `freeHue`, `parents`, `_gitAgo`, `_gitMergeGlyph`, `_gitHash`, `_gitIdenticon`, `_gitAvatar`, `_gitActorChip`, `_gitLifecycleChip`, `created`, `text`, `_gitLcWhoDup`, `lc`, `_gitDayLabel`, `same`, `_gitLaneHue`, `hs`, `_gitGraphDayRow`, `lanes2`, `_gitNoteMark`, `_gitGraphRow`, `isMerge`, `isHead`, `refNames`, `_gitCommitRow`, `_gitToSyncHtml`, `_gitCommitFilesHtml`, `rec`, `_gitGraphWcRow`, `_gitGraphHtml`, `allCommits`, `allWc`, `rowInfo`, `un`, `unNames`, `unBase`, `unSup`, `wipW`, `tags`, `lg`, `_gitTipEl`, `_gitTipHide`, `_gitTipHideSoon`, `_gitRel`, `_gitAbs`, `_gitInitials`, `_gitTipShow`, `subject`, `body`, `note`, `author`, `iso`, `short`, `cardRepo`, `head`, `cx`, `_gitWire`, `go`, `wire`, `on`, `open`, `t0`, `toggle`, `br`, `openMenu`, `_gitWireReview`, `_gitMsgInput`, `_gitBtn`, `gitStage`, `gitDiscard`, `gitCommit`, `st`, `msg`, `staged`, `gitCommitMenu`, `gitRepoMenu`, `gitSyncChanges`, `did`, `gitSync`, `gitAmend`, `_gitShowWorktree`, `has`, `gitCreateWorktree`, `_gitSwitch`, `_gitNewBranch`, `gitBranchMenu`, `brName`, `gitDeleteBranch`, `gitDeleteBranchMenu`, `gitRenameBranch`, `cur`, `gitCreateBranchAt`, `gitForkBranch`, `gitCherryPick`, `gitRevert`, `gitResetMenu`, `_gitReset`, `_gitHistoryConflict`, `gitRemoveWorktree`, `gitPruneWorktrees`, `gitLockWorktree`, `gitUnlockWorktree`, `gitCreateTag`, `m`, `gitDeleteTag`, `gitPushTags`, `gitWorktreeMenu`, `gitShowDiff`, `gitOpenAllChanges`, `_setDiffPath`, `_setDiffScope`, `_setEditsBase`
- `webui/assets/app/21-diff-markdown.js`: `approveDiff`, `undoDiff`, `rem`, `approveEdits`, `rejectEdits`, `undoEdits`, `_readable`, `_isImage`, `_isVideo`, `_previewRequested`, `_carryPreviewRequest`, `_promoteLinkedImages`, `_inlineImages`, `drop`, `_markdownFilePath`, `openInEditor`, `showImage`, `closeImage`, `mdToHtml`, `decorateHtmlPreviews`, `renderAnswerBubble`, `_mdRender`, `appendAnswer`, `linkifyNodes`, `so`, `_resolveLink`, `_demote`, `_gate`, `linkifyFiles`, `linkifyAll`, `_chatSearchPatterns`, `_chatSearchGlobMatches`, `_chatSearchWordMatches`, `_chatSearchWordRanges`, `_chatSearchClearMarks`, `_chatSearchSetCount`, `_chatSearchActivate`, `_chatSearchMove`, `next`, `_chatSearchApply`, `_chatSearchScheduleRefresh`, `closeChatSearch`, `toggleChatSearch`, `_setMdRaf`, `_setPreviewAll`
- `webui/assets/app/22-terminal-memory.js`: `_termSel`, `_termReadOnly`, `_termInputMode`, `termTabs`, `rows`, `termSelect`, `_termLine`, `termClear`, `termReset`, `termClose`, `_termTabKey`, `termNew`, `termSend`, `termKey`, `_termTick`, `_termStart`, `loadMemories`, `q`, `memKindsInit`, `list`, `memoryAdd`, `content`, `memoryForget`, `memoryPurge`, `paletteItems`, `_setPalDyn`, `_setPalHi`, `_setPalList`
- `webui/assets/app/23-layout-boot.js`: `loadPaletteDynamic`, `renderPalette`, `query`, `paintPalHi`, `paletteKey`, `openPalette`, `closePalette`, `revealToken`, `copyToken`, `saveToken`, `_tabTop`, `z`, `_setTabs`, `_dockControlSettle`, `_ctlShellUrl`, `_ctlShellWatch`, `_deckPanelUrl`, `_dpZoom`, `_dpGeoGet`, `_dpGeoSave`, `_dpNarrow`, `_dpAnchor`, `left`, `top`, `_dpFreeClamp`, `_dpRailState`, `_dpPaint`, `_dpScopeLabel`, `_dpTaskNode`, `nodes`, `n`, `_dpPostReady`, `_dpFilterState`, `_dpPushFilter`, `_dpSend`, `_dpPostTeam`, `_dpPostAgent`, `_dpPostAgentsAction`, `_openDeckPanel`, `_ensureDeckPanel`, `_closeDeckPanel`, `_dpResize`, `bind`, `move`, `up`, `_dpDrag`, `_dpClampOnly`, `_closeSessionsChrome`, `showControl`, `showArtifacts`, `showMarket`, `openMarketKind`, `showSessions`, `goControlDetached`, `goControl`, `goSession`, `goArtifacts`, `goMarket`, `_panelRoom`, `avail`, `ow`, `_dockRoomW`, `_toolsRoomW`, `_dockMaxW`, `_fitPanels`, `over`, `order`, `cur`, `_isDrawer`, `_drawerVar`, `positionDrawerResizers`, `bh`, `edge`, `bindResizer`, `_vw`, `_overlayLeft`, `_overlayRight`, `_toggleMobileDrawer`, `_persistPanes`, `_restorePanes`, `toggleLeftPanel`, `toggleRightPanel`, `_panelShown`, `updateSessBadge`, `renderChatHead`, `_copySessionName`, `_copySessionPath`, `revealActiveSession`, `_centerActiveRow`, `_bindSessBadgeReveal`, `_pageScale`, `_paintPaneState`, `_settleHandles`, `tick`, `_railGroupsOpen`, `_paintRailToggle`, `_anyInspOpen`, `_paintInspToggle`, `_qmode`, `_qmodePaint`, `_qmodeToggle`, `show`, `applyZoom`, `zoomBy`, `_renderCmdChips`, `push`, `_scheduleJump`, `_growField`, `_growInp`, `_growPlan`, `_growGoalEdit`, `ext`, `bindRailTools`, `setOpen`, `_sessTeamOptions`, `bindSessView`, `bindSessionFilter`, `_refreshPageData`, `_panels`, `_restartArrival`, `_offerReload`, `_checkBuild`, `_ctxPollTick`, `_pollOnly`, `_bindInlineActions`, `invoke`, `closest`, `_setActiveTitle`
- `webui/assets/app/24-graph3d.js`: `graph3dSessionQS`, `graph3dToken`, `graph3dLoadGraph`, `g3dEsc`, `g3dClamp`, `g3dGroupOf`, `g3dColor`, `hue`, `graph3dBuildGraph`, `files`, `add`, `a`, `j`, `graph3dStep`, `f`, `graph3dCreate`, `resize`, `project`, `visible`, `draw`, `tick`, `wake`, `paintStat`, `paintGroups`, `paintSide`, `pick`, `endDrag`, `expand`, `take`, `load`, `onResize`, `graph3dOpen`, `close`, `onKey`, `graph3dMount`, `graph3dBindCodebaseMenu`
- `webui/assets/app/25-artifacts.js`: `_fmtSize`, `_fmtDate`, `loadRegistryArtifacts`, `rows`, `open`, `loadSessionsRegistry`, `loadArtifactsRegistry`
- `webui/assets/orbit/01-api.js`: `$`, `esc`, `short`, `genState`, `fillSelect`
- `webui/assets/orbit/02-popovers.js`: `_popoverKeys`, `items`, `step`, `openPopover`, `h`, `k`, `closePopover`, `uiDialog`, `uiAsk`, `uiConfirm`, `uiNotice`, `toast`
- `webui/assets/orbit/03-agents.js`: `_gm`, `sc`, `ids`, `avail`, `widest`, `hid`, `voidP`, `w`, `_ctxN`, `ctxChip`, `itemHtml`, `listHtml`, `hits`, `roster`, `commit`, `_items`, `_paint`, `toggleGroup`, `teamsOnly`, `txt`, `byN`, `rows`, `on`, `clear`, `a`, `pool`, `members`, `fld`, `growDesc`, `bad`, `lines`
- `webui/assets/orbit/04-org.js`: `zoomCenter`, `_td`, `_tm`, `px`, `_tEnd`, `agents`, `boxW`, `measure`, `kids`, `add`, `place`, `cx`, `roots`, `mgr`, `tip`
- `webui/assets/orbit/05-constellation.js`: `q`, `sameMode`, `d`, `cx`, `dim`, `vb`, `keep`, `apply`, `parse`, `v`, `mx`, `dx`, `_td`, `_tm`, `g`, `cur`, `subs`, `jobs`, `jobY`, `top`, `n`, `agents`, `nodes`, `from`, `mem`, `cw`, `msgs`, `gatherMenu`
- `webui/assets/orbit/06-jobs.js`: `pri`, `labs`, `n`, `cs`, `conf`, `subs`, `_cmp`, `d`, `dur`, `det`, `s`, `jobs`, `ca`, `canRun`, `crew`, `relHtml`, `_body`, `el`
- `webui/assets/orbit/07-routines.js`: `_pad2`, `_pad2h`, `cronFromPreset`, `presetFromRoutine`, `isNum`, `time`, `title`, `agents`, `q`, `syncTrig`, `close`, `onKey`
- `webui/assets/orbit/08-feed.js`: `receive`
- `webui/assets/orbit/09-app.js`: `addBar`, `_cands`, `genExtra`, `_jsonFill`, `isRt`, `list`, `instruction`, `onlyEmpty`, `runs`, `when`, `writes`, `why`, `seed`, `before`, `_sel`, `move`, `up`, `description`, `opt`, `color`, `a`, `inTeam`, `allRoutines`, `designated`, `sessRows`, `keepStatus`, `_markReady`, `job`, `frag`, `check`, `initPanels`, `persist`, `refit`, `x0`, `focusConstellationNode`, `cssEsc`, `t`, `near`
- `webui/assets/orbit/orbit.css`

**webui/console.html** (1 files, 0 symbols):

- `webui/console.html`

**webui/graph3d.html** (1 files, 0 symbols):

- `webui/graph3d.html`

**webui/index.html** (1 files, 0 symbols):

- `webui/index.html`

**webui/sw.js** (1 files, 0 symbols):

- `webui/sw.js`

<!-- arch-inventory:end -->
