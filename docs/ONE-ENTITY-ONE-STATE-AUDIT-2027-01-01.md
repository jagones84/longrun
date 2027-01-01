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
2027-01-01), then the class fix in branch `evo/one-entity-one-state-20270101`
(worktree `longrun-wt-state`). Every row names the places that compute the same truth
today (file:line), the single home chosen, and the outcome in this mandate (`UNIFIED`
or `DIAGNOSIS` — the diagnosis is written here so the next owner does not re-derive
it).

## The subjob state machine (the mandate's item 1, shipped)

Home: `src/longrun/orchestrate/receipts.py` over the durable subjob row in the job
store (`jobs.json`). Canonical lifecycle:

    delivered -> working <-> parked | waiting -> done | failed (terminal)

* `subjob_state` / `subjob_is_open` read the durable row (never process memory).
* `apply_transition` / `subjob_transition` are the ONE transition writer; each
  transition is appended to the row's `transitions` history (bounded) and published as
  `job.subjob.state`.
* `claim_delivery_once` (every delivery door: `sessions.send`, `agentcall.steer`, the
  job engine): the receipt lives as long as the SUBJOB — a durable receipt for an open
  unit is honoured even after its owning pid died (a restart no longer reaps it and
  re-delivers the same open subjob; exemplar J34.1 / J37.1). A fresh `attempt` is a
  new unit; a terminal subjob is claimable again (a genuine re-run).
* Park is a state of the subjob: the job engine records `parked` at a drain boundary
  and never retries it; boot `reconcile()` marks a child whose checkpoint says parked
  and KEEPS its checkpoint (no redelivery, no turnstate drop); `merge_plan_subjobs`
  never clobbers an OPEN row with a fresh `pending` one; `watch_parked_subjob` waits
  on the durable state and concludes the subjob ONCE when the continued turn ends.
* The sender waits on the state: `delivery.wait_on` resolves a subjob-tagged wait
  from `receipts.subjob_state` (terminal done/failed; open = still suspended) and no
  longer feeds a team-job id to the in-memory Orbit registry; for a plain turn whose
  Orbit job was lost to a restart it falls back to the durable peer state (checkpoint
  + transcript; a parked peer is a suspension, never a completion).
* `delegate.status` reads the same vocabulary (`state` on each unit: parked / waiting
  / working / done / failed).
* The peer completion notice is delivered ONCE: `_watch_send` persists
  `handoff_delivered` in the durable wait registry BEFORE delivering and boot
  `delivery.resume()` skips an already-notified record (exemplar 3: 5 notices in 5 h).

## Audit of class — entities whose truth is computed in 2+ places

| # | Entity / truth | Places computing it at base | Single home | Outcome |
|---|---|---|---|---|
| 1 | Subjob liveness / openness | receipt keyed `(job, subjob, attempt)` with pid reap; `subjob_is_open` status list; job store subjob `status`; turnstate `parked` invisible to the engine | `orchestrate/receipts.py` state machine over the durable job row | UNIFIED |
| 2 | Subjob delivery receipt ("was it delivered?") | receipt reaped on owner-pid death (lives as long as the process/turn) | same machine: a durable receipt of an open subjob is never reaped; terminal releases it | UNIFIED |
| 3 | Park / wait of a child while its subjob is open | turnstate `parked` only; engine saw only drain/retry; `subjob_units` ignored it | `parked`/`waiting` are states of the subjob read by dispatcher, engine, `delegate.status` | UNIFIED |
| 4 | Peer completion of a `sessions.send` wait | in-memory Orbit job registry; sends registry `state`; transcript; job store | `delivery.wait_on`: subjob state when tagged; durable peer state (checkpoint + transcript) when the Orbit job is gone | UNIFIED |
| 5 | "The completion notice was already delivered" | `_SENDS[mid]["handoff_delivered"]` memory-only | durable wait registry record, written BEFORE delivery; boot `resume()` skips it | UNIFIED |
| 6 | "A turn is running on this session" | `events._ACTIVE_CHAT` (memory), `inflight_turns.json`, `turnstate` state, `api_v02` `run:` records | `inflight` + `turnstate` (live registry vs durable checkpoint) | DIAGNOSIS — the live set is rebuilt at boot; the three writers are consistent today but not one writer |
| 7 | "This session's turn was interrupted and must resume" | orphan stamp, inflight candidates, journal verdict, `turnstate.resumable()`, restart ticket, durable stop | `inflight.recover` (one policy) | DIAGNOSIS — single policy, several inputs (kept) |
| 8 | "The peer's work is finished" (job engine) | Orbit job registry (memory), `jobs.json` job/subjob rows, transcript | job store for jobs/subjobs; Orbit stays the per-turn runner | DIAGNOSIS |
| 9 | "The wait token is valid" | memory `_SENDS`, disk `sends.json`, idempotency map `messages/idem/`, subjob receipt | `sends.json` (wait token) + subjob state machine (delivery) | UNIFIED (receipt); idem map is a per-key concern, kept separate |
| 10 | REMAINS chain identity and budget | counter file `remains/<sid>.json`, continuation mark re-derived from the last user message, sender envelope | `plan/remains_loop.py` | DIAGNOSIS — one module owns both; the mark is transcript-derived on purpose |
| 11 | "Failures belonging to THIS turn" | journal rows filtered by `since` (chat worker) vs `since=None` on the restart-resumed close (`inflight.py`) | `plan/remains_reconcile.py` + the resumed close now passes the turn's real `since` | UNIFIED |
| 12 | "Is this branch merged / disposed" | `remains_loop._ancestor_state` vs `diagnostics.worktree_issues()` at close | diagnostics + delegated resolver | DIAGNOSIS |
| 13 | "Is this register entry closed" | filename suffix vs frontmatter `status:` | `harness/checks/autodebug_register.py` parser | DIAGNOSIS |
| 14 | Completion notice producers | `delivery._watch_send`, `jobs._notify`, `routines`, `telegram.notify_operator` | one producer per entity kind; the `sessions.send` notice is now at-most-once (row 5) | DIAGNOSIS for the other producers |
| 15 | Turn start-time continuity | `turnstate.started_ts`, inflight record `started_ts`, events `t0` | `turnstate` origin | DIAGNOSIS |
| 16 | Telegram "one live reply, one queue" | `_live`, `_pending`, `_relay_items`, `binding.active_chat` | telegram channel single relay | DIAGNOSIS |
| 17 | "Is a session busy / recent / stopped" | `_RECENT_TURN` window, `events.turn_active`, durable stop, reactivation in `inbox.deliver` | `util/inbox.py` + `util/steering.py` | DIAGNOSIS |
| 18 | "The wake/notice was scheduled" | `_WAKE_SCHEDULED`, `_WATCHING`, `_SENDS` (process memory) | durable wait record for sends; wake scheduling stays process-local and is re-armed at boot | DIAGNOSIS |

## Recurring REMAINS voices — generator per voice (REMAINS untouched)

| Recurring voice (live `telegram` journal, 2027-01-01) | Generator | Outcome |
|---|---|---|
| Unreported tool failure re-created at every close | `remains_reconcile.observed_failures` window, plus `since=None` on the restart-resumed close re-scanning the last 600 journal rows as if they were this turn's | FIXED — the resumed close passes the turn's checkpoint origin as `since`; pin `08d6414aaeed` (B1–B3) |
| `sleep 30` killed mid-turn by a restart | drain kills the running background shell; the turn's durable checkpoint survives and resumes, and a parked subjob now keeps its state (no redelivery/retry) | FIXED for the turn/subjob lane (park state + checkpoint resume); background shell handles (`tools/bgjobs.py`, `api_v02.RUNS`) remain process-lifetime — DIAGNOSIS |
| scratch file lost mid-turn (`.longrun/scratch/...: No such file`) | `.longrun/scratch/` is unowned scratch with no durable owner; a killed turn's scratch is not restored | DIAGNOSIS — scratch is a user/agent artifact, not harness state; the durable truth is the transcript + checkpoint |
| unmerged `evo/*` branch item never resolvable | `remains_reconcile.unmerged_branch_items` regenerates the branch at every close until merged | DIAGNOSIS — the item is real while the branch lives; disposing the branch closes it |
| observed tool failure no state machine owns to the end | tool failures are journaled and filed in the register, but non-subjob tool calls have no entity state machine past the turn close | DIAGNOSIS — subjob failures are now terminal through the state machine; generic tool failures stay journaled + registered |
| duplicate delivery loop (J34.1 9x / J37.1 4x in 32 min) | receipt lived as long as the process and park was invisible to the subjob machine | FIXED — one state machine (above); pin `7c72e3a0bba0`, live `tests/live/v218_one_entity_one_state_park.py` |
| completion notice repeated (5 times in 5 h, same message_id) | `handoff_delivered` memory-only + wait stuck on "peer job no longer tracked" + boot re-arm | FIXED — durable flag before delivery, durable wait resolution; pin `ab4aee7c97ae` |

## Verification performed

* Deterministic pins (all GREEN): new `7c72e3a0bba0` (17/17), `ab4aee7c97ae` (7/7),
  `08d6414aaeed` (7/7); regressions `5f11a9d6944d` (32/32), `8781b8b3589f` (15/15),
  `e5c1a7b39d24` (41/41), `c67f811f4858` (26/26), plus `b613de8fd5ff`,
  `3566df26638a`, `e3023adbf582`, `0d6f35b491d6`, `d28ea72b2601`, `a0824f3d34d4`
  re-verified after the refactors.
* Live isolated instance with REAL sessions (`tests/live/v218_one_entity_one_state_park.py`,
  stub model endpoint, throwaway data home): parent→child chain, park mid-turn, parent
  retries from both doors, restart across the park → 10/10: ONE delivery message,
  ONE `parked` transition, ONE `done` conclusion, redeliveries no-op with the original
  message_id, instance alive.
* `scripts/check.sh`: PASS (syntax, lint 304/304, types 94/94, coupling 0, private
  imports 0, encaps 5/5, cohesion 21/21, fail-open 0, badge + arch regenerated).
* Battery fast on the final tree `8be1d771`: 2163/2169, FAIL=6 — the SAME six
  pre-existing reds reproduced identically on the base checkout `4fb20d90`
  (`cc40c404a6c7`, `eb46bf19847d`, `7d8fbb21d497`, `39b4919681df`, `a696772be592`,
  `7be38bfde7c3`; same failing checks), plus the pre-existing non-blocking quarantine
  item `fad65c1201cc`. No new red.
* Scope note: no merge, no production restart (integration is Muse's). Branch
  `evo/one-entity-one-state-20270101` in worktree `longrun-wt-state`.
