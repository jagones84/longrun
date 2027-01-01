# One entity, one truth — class audit (2027-01-01)

Mandate: operator order 2027-01-01 19:49 (John, via Muse). The rule: an entity that
lives across several components has ONE durable state machine in ONE home. Every
transition is recorded there; every component READS that state — nobody re-derives it
from private timers or local copies. A suspension (park, wait, pause) is a STATE of the
entity, never a closure: an entity's life is measured on its own terms, not on those
of one of its parts (a turn ending != the work finished). No blind retry: whoever
cannot see a conclusion waits on the entity's durable state.

The messenger is never the defect: REMAINS stays as it is and keeps reopening the real
problems it finds. A loop that spins is the fault of the defects that keep GENERATING
its voices; those generators get fixed.

## Method

Gap analysis against live `src/` at base `4fb20d90` (Experimental-Refactor,
2027-01-01). Every row names the places that compute the same truth today (file:line),
the single home chosen, and the outcome in this mandate (`UNIFIED` or `DIAGNOSIS`).

## Audit of class — entities whose truth is computed in 2+ places

| # | Entity / truth | Places computing it today | Single home | Outcome |
|---|---|---|---|---|
| 1 | Subjob liveness / openness ("is this unit in flight?") | `orchestrate/receipts.py` `claim_delivery` keyed `(job, subjob, attempt)` with pid-liveness reap; `subjob_is_open` status list in the same file; job store `jobs.json` subjob `status`; session turn checkpoint `turnstate` `state=parked` (invisible to the job engine) | `orchestrate/receipts.py` subjob state machine over the durable `jobs.json` subjob row | UNIFIED |
| 2 | Subjob delivery receipt ("was it delivered?") | `job_dispatch.json` receipt reaped on owner-pid death (lives as long as the process / turn) | same durable subjob state machine: a non-terminal subjob is never claimable again from ANY door; terminal releases it | UNIFIED |
| 3 | Park / wait of a child while its subjob is open | turnstate `parked` (agent drain), job engine sees only drain/retry, `delegate.status` reads turnstate directly, `receipts.subjob_units` ignores `parked` | subjob state machine: `parked` / `waiting` are states of the subjob, read by dispatcher, job engine, `delegate.status` | UNIFIED |
| 4 | Peer completion of a `sessions.send` wait ("is the peer done?") | Orbit in-memory job registry (`orbit/orchestrator.py`), sends registry `state` in `messages/sends.json`, peer transcript (`stores.turn_reply`), durable `jobs.json` | ONE durable resolution reader over the wait registry: a subjob-tagged / turn send resolves from the durable job/subjob state and the peer turnstate, never from the in-memory Orbit map only | UNIFIED |
| 5 | "The completion notice was already delivered" | `_SENDS[mid]["handoff_delivered"]` memory-only (`util/delivery.py`) — lost on restart and flushed only accidentally | durable wait registry record on disk (written at the moment the handoff is delivered) | UNIFIED |
| 6 | "A turn is running on this session" | `events._ACTIVE_CHAT` (memory), `inflight_turns.json`, `turnstate` state, `api_v02` `run:` records | `inflight` + `turnstate` (existing split: live registry vs durable checkpoint) | DIAGNOSIS |
| 7 | "This session's turn was interrupted and must resume" | `stores.reconcile_orphan_turns` stamp, inflight candidates, journal verdict, `turnstate.resumable()`, restart ticket, durable operator stop | `inflight.recover` (existing single recovery policy) | DIAGNOSIS |
| 8 | "The peer's work is finished" (job engine) | Orbit job registry (memory), `jobs.json` job row, subjob row, transcript | job store is the durable home for job/subjob; Orbit remains the per-turn runner | DIAGNOSIS |
| 9 | "The wait token is valid" | memory `_SENDS`, disk `sends.json`, idempotency map `messages/idem/`, subjob receipt | `sends.json` + subjob state machine | UNIFIED (receipt) / DIAGNOSIS (idem map is per-key, separate concern) |
| 10 | REMAINS chain identity and budget | counter file `remains/<sid>.json`, continuation mark re-derived from the last user message (`httpapi.py`), sender envelope codec | `plan/remains_loop.py` | DIAGNOSIS |
| 11 | "Failures belonging to THIS turn" | journal rows filtered by `since` (chat worker) vs `since=None` on the restart-resumed close (`inflight.py`) | `plan/remains_reconcile.py` `turn_failures` | DIAGNOSIS — restart-resumed close re-scans the last 600 journal rows |
| 12 | "Is this branch merged / disposed" | `remains_loop._ancestor_state` (git merge-base) vs `diagnostics.worktree_issues()` at close | diagnostics + remains_loop resolver (delegated) | DIAGNOSIS |
| 13 | "Is this register entry closed" | filename suffix vs frontmatter `status:` | `harness/checks/autodebug_register.py` parser | DIAGNOSIS |
| 14 | Completion notice producers | `delivery._watch_send`, `jobs._notify`, `routines`, `telegram.notify_operator` | each producer has its own entity; delivered-once is per send record | DIAGNOSIS |
| 15 | Turn start-time continuity | `turnstate.started_ts`, inflight record `started_ts`, `events` `t0` | `turnstate` (origin) | DIAGNOSIS |
| 16 | Telegram "one live reply, one queue" | `_live`, `_pending`, `_relay_items`, `binding.active_chat` | telegram channel (single relay) | DIAGNOSIS |
| 17 | "Is a session busy / recent / stopped" | `_RECENT_TURN` window, `events.turn_active`, durable stop `steering.stopped`, reactivation in `inbox.deliver` | `util/inbox.py` + `util/steering.py` | DIAGNOSIS |
| 18 | "The wake/notice was scheduled" | `_WAKE_SCHEDULED`, `_WATCHING`, `_SENDS` — process memory | `delivery.py` durable record for sends; wake scheduling stays process-local (idempotent re-arm at boot) | DIAGNOSIS |

## Recurring REMAINS voices — generator per voice

REMAINS itself is untouched (reopens real problems; the reopen mechanism stays as it
is and keeps working at the end of this mandate). What gets fixed are the generators:

| Recurring voice | Generator | Outcome |
|---|---|---|
| Unreported / unresolved tool failure re-created at every close | `remains_reconcile.observed_failures` window, plus `since=None` on the restart-resumed close (`inflight.py`) re-scanning the last 600 journal rows as if they were this turn's | fixed: the resumed close passes the turn's real `since` |
| Unmerged evo branch item never resolvable | `remains_reconcile.unmerged_branch_items` regenerates the branch at every close until merged; it is a genuine open item while the branch lives | diagnosis written; item stays real (disposing the branch closes it) |
| Process killed by restart mid-sleep / mid-tool | `turnstate.pending_tool` checkpoint + boot resume exist; background runs (`api_v02.RUNS`) do not survive; the job engine re-dispatches a parked child as a new delivery because the receipt was pid-scoped | fixed for deliveries: park is a subjob state, receipt lives as long as the subjob; surviving parked turns resume without a second delivery |
| Scratch/ledger lost mid-turn | `.longrun/scratch/` is unowned scratch; the durable per-turn truth is `turnstate` + journal | diagnosis written |
| Observed failure no state machine owns to the end | tool failures journaled but not owned past the turn close | diagnosis written |

This table is filled with the evidence and the final outcome of each row at the end of
the mandate.
