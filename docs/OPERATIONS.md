# Agent turns — never kill them, never declare them dead

> The restart-safety essentials are mirrored in `AGENTS.md` §"Non-negotiables" (loaded by both the
> IDE agent and Longrun's own agents); this file is the full procedure.

A running turn is live work: a model call, files being written, a plan in flight. Killing it
silently is the worst failure this harness can have, and the operator has said so
("agents that stop unexpectedly ... that's the worst thing can happen"). These rules are
mandatory for every agent working in this repository.

## Before ANY service restart

1. **Proof of idleness first.** A restart is allowed only when BOTH gates are empty — no live chat
   turn AND no detached tool/background job still writing:

   ```bash
   TOKEN=$(grep -m1 '^LONGRUN_TOKEN=' "$(git rev-parse --show-toplevel)/.env" | cut -d= -f2-)
   curl -s -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8790/api/chat/live      # {"active": []}
   curl -s -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8790/api/tools/running   # {"running": []}
   ```

   The first must answer `{"active": []}` and the second `{"running": []}`. If anything is active,
   **wait**; re-check every few seconds.
   Never chain it (`curl … && systemctl --user restart longrun`): `&&` runs on a NON-empty answer too.
   Parse the JSON and exit when a list is not empty — on 2026-11-16 this exact chain restarted the
   service under session `5033e643711a` (resumed from `service.resume`, but still an avoidable abort).
   The `.env` path is repo-anchored so the command works from any directory (a relative `grep` would
   yield an empty token and a 401); if the service gets its token from an `EnvironmentFile` instead,
   substitute that as the source.
   **The harness's OWN restart now enforces this in code** (`core/restart.schedule_restart`, 2026-12-04):
   `harness.restart` / the Telegram `/restart` read the durable in-flight set and, when a session OTHER
   than the requester has a turn in flight, write their ticket and DEFER the exit until that set is
   empty — bounded by `runtime.restart_idle_wait_secs` (default 1800 s; a safety valve for a stuck turn;
   `0` restores the old immediate exit). The requester's OWN turn is excluded, so a self-restart still
   exits at once and its ticket resumes it. Before this, a parallel session's restart `os._exit(0)`d the
   whole process and killed the architect's in-flight turn three times (ledger 2026-12-04 23:15/23:22/23:27);
   `0ee3238aad64_restart_idle_safety` pins the new behaviour.
   **The unit never kills a detached job (2026-12-31).** `deploy/longrun.service` sets
   `KillMode=process`, so `systemctl --user restart` signals ONLY the main process — the
   DETACHED background jobs the harness runs for long tools (`tools/bgjobs.py`,
   `start_new_session=True`) stay in the cgroup but are no longer signalled, so they survive
   the restart and the resumed turn re-attaches instead of re-running. The systemd default
   (`control-group`) killed them mid-run. Invariant: **a service restart never silently
   destroys in-flight work.**
2. Never `kill`, `pkill`, `kill -9` or `systemctl stop` the service to make a change land.
   `systemctl --user restart longrun` is the only supported form, and only under rule 1.
3. Announce it in the same message: what changed, why the restart, and that a turn was or was
   not running. A silent restart is a hidden data loss.
4. A parallel stream may restart the service at any time. Re-read `ActiveEnterTimestamp`
   (`systemctl --user show longrun -p ActiveEnterTimestamp`) before blaming your own code for a
   turn that "stopped".

## After a restart

5. Read the recovery record — it names what was resumed, not what was lost:
   `curl -s -H "Authorization: Bearer $TOKEN" 'http://127.0.0.1:8790/api/events?kind=service.resume'`
   (`$TOKEN` as in rule 1; or read the `service.resume` row in `data/events.db`).
   `{"running": [...], "resumed": [...], "skipped": [...]}` is the answer.
6. A session with a trailing unanswered `user` turn (its `interrupted` stamp set) may already be
   running again in the background: the harness delivers a `[Harness restart]` continuation message
   and resumes the turn in place — with NO error banner when the resume succeeds.
   **Read the stored history before re-briefing**
   (`curl -s -H "Authorization: Bearer $TOKEN" 'http://127.0.0.1:8790/api/history?session=<id>'`);
   sending the same brief twice is a defect, not a retry.
7. Never report "the agent stopped / the work was lost" until you have quoted, for that session:
   the session id, the last message index, and whether a `[Harness restart]` message follows.

A **durable stop** is not undone by a restart (2026-12-31). `sessions.stop` and the UI Stop
record a durable marker (`util/steering.mark_stopped`) that rides the turn's abort guard
(`is_aborted`) AND makes boot's `inflight.recover` SKIP the session, so a stopped session STAYS
stopped; the marker clears only on an explicit new turn (`session.reactivated` names who woke it).
`sessions.stop` also RESOLVES its target to the CURRENT live session and READS BACK the measured
post-state (`stopped` / `running` / `was_running` / `killed`) — an ack is not a result, so never
narrate a stop the tool did not measure.

## Diagnosing "an agent stopped"

8. There are exactly three causes. Name the one you measured; do not guess:
   - **Killed by a restart** — the session carries the `interrupted` stamp and its transcript
     ends on an unanswered `user` turn (a resume that was genuinely impossible ends on the honest
     "could not be resumed" banner instead). Check `service.resume` (rule 5): it was resumed, or
     it is waiting for the operator.
   - **Blank / unusable model reply** — an empty assistant turn followed by harness nudges
     (`harness → LLM NUDGE`), or `error_detail: "empty reply from the model"`. The turn is closed
     with an explicit record; it is not silent. The transport now records `finish_reason` /
     `reasoning_tokens`, and a reasoning-only reply fails over to another model.
   - **Orphaned run row** — `runs.status = 'running'` with a `ts` older than the current process.
     `tracing.reconcile_orphans()` closes these at boot as `interrupted`; report the count from
     `runs.reconciled`, never edit `events.db` by hand.
9. The UI rail reads in-process runs only; the `runs` table is the audit. A row is not evidence
   that something is running now — `/api/chat/live` and `/api/tools/running` are.

## The worktree is shared

10. Several agents edit these same files. Work in an isolated evolve worktree
    (`evolve.create{name, self:true}` — never edit the shared checkout in place), never
    `git add -A`: stage the files you actually changed (and, in a file another agent is
    editing, only your hunks). Land via `evolve.commit` -> `evolve.review` ->
    `evolve.merge` onto `Experimental-Refactor` (the working branch; `master` is
    operator-only backup) — harmonising with `CONTRIBUTING.md` §"Branches and releases"
    and the gitevolve skill. One branch integrates at a time; the integrator merges
    and restarts (see `docs/UPDATING.md`).

## A document's freshness date

11. Every document in the architecture set carries `arch-stamp: commit=<sha>
    date=<YYYY-MM-DD>` — a CLAIM that its content was revised against the code at
    that commit. It advances ONLY against a review entry in `docs/reviews.jsonl`
    (the range read, the outcome, the date); the generator refuses anything else
    and PRINTS the refusal, and nothing is stamped when the harness package is not
    importable (fail-closed). Never hand-edit a stamp: a stamp no entry covers is
    a defect the diagnostics report as `docs.stamp_unreviewed`.
12. Run a round: `python3 scripts/doc_review.py status` (drift per document, exit
    2 = a stamp with no review behind it), `plan` (the commit range and the
    changed paths each due document must be read against), then `record --file F
    --outcome updated|verified|deferred [--note …]` per document, and `stamp` to
    advance what is now backed. `deferred` REQUIRES the reason in `--note`. The
    recurring owner is the Doc Keeper round (`doc-keeper`, cadence
    `config/docs.yaml` `doc_review.cron`), separate from the Janitor so neither
    starves the other. The keeper is SCHEDULE-ONLY (2027-01-01):
    `doc_keeper.refusal_for` refuses any agent-originated turn at
    `sessions.send`/`agentcall` and on delegation, so do NOT try to trigger a
    round — the next scheduled one covers the perimeter; the verdict is also live
    at `GET /api/diagnostics`
    (`docs.stamp_unreviewed`, `docs.review_overdue`, `docs.never_reviewed`, plus
    the per-file rows in `metrics.doc_review`).
13. Perimeter and threshold are config, never code: `doc_review.files` (reviewed),
    `doc_review.generated` (rewritten by a generator, no judgement),
    `doc_review.excluded` (deliberately out, each with its reason),
    `doc_review.threshold_commits`. A document in none of them is limbo — add it
    to a list, or state why it is out.
