#!/usr/bin/env python3
"""Job retention — the LIFETIME half of the team-job store.

2027-01-01 (operator: *"i see jobs associated remains to sessions that has been
reset (so i ask you whats the lifecycle of jobs? when are they supposed to be
deleted as objects?)"*). Measured on the live home (`~/.longrun/data/jobs.json`):
123 records, 103 `done` / 19 `partial` / 1 `error`, the oldest 18 days old, and
NO deletion path in the store besides the operator's one-by-one `job.delete`.
Every comparable store carries a retention (`cost_retention_days`,
`graph_orphan_days`, `checkpoints.MAX_CHECKPOINTS`); jobs.json had none — its
SELECTION had a rule (who may read a job), its LIFETIME had none. 25 records
were still attached to sessions that had been RESET (0 messages, 0 tool cards on
disk), which is how the operator met it.

This is `prune`: the one home of the rule "a FINISHED job has a lifetime".

* A job is reaped ONLY when its status is TERMINAL — `created` / `blocked` /
  `queued` wait for their blockers or the scheduler, `running` has a worker
  thread, and none of them is ever touched, however old.
* A terminal job is reaped when it is AGED: closed longer ago than
  `config/jobs.yaml → jobs.retention_days` (falling back to the creation stamp
  for a record that never wrote one). `0` keeps the store for ever.
* …or when it is ABANDONED: nobody it names still exists (the shape
  `scrub_agent` leaves on a session delete — an emptied crew, unreachable by
  every dispatch, wait and panel scope for ever).

Removal is NOT re-implemented here: every reaped id goes through
`JobRegistry.delete`, the ONE removal door, so the `blocked_by` scrub of the
dependents and the id-sequence retraction stay in one place.

Placed in `orchestrate/` (not `harness/checks/`): the boot pass and the HTTP
route import it, so it is part of the running app. Extracted whole from
`orchestrate/jobs.py`, which crossed the 3000-line cohesion ratchet — the same
move `orchestrate/job_overlay.py` records.
"""
import time

#: The statuses a job can END in — no worker in flight, no sweep will ever touch
#: it again (`reconcile` re-arms `running` only, the scheduler dispatches
#: `created` / `blocked` only). ONLY these may be reaped.
TERMINAL_STATUSES = ("done", "partial", "error")


def _jobs():
    """The job store module, imported lazily so this module never adds an import
    edge to the app's own load order (`jobs.py` is imported by `agents.py`, which
    is imported by half the app)."""
    from longrun.orchestrate import jobs as jobs_mod
    return jobs_mod


def retention_days():
    """The configured window in days, or `None` when the policy cannot be read.

    ONE home for the number: `config/jobs.yaml → jobs.retention_days`, surfaced by
    `jobs.config()` (shipped default + clamp live there). `None` means "no age
    rule" and is also the safe answer when the policy cannot be read — the sweep
    then still applies the abandonment rule only.
    """
    try:
        return int(_jobs().config()["retention_days"])
    except Exception:  # noqa: BLE001 — an unreadable policy disables the age rule
        return None


def crew_alive():
    """The agent ids that still exist, as a set. Empty = the roster is unknown.

    `REGISTRY.list()` publishes `agents` as a LIST of records (the raw file is a
    session-keyed map) — the same shape the live overlay reads
    (`orchestrate/job_overlay._roster_cached`). Reading it as a map raises, and
    every crew would then look unverifiable: the sweep would silently never reap.
    An unreadable registry returns the empty set, and `prune` requires a
    NON-empty roster before it will call a job abandoned — a bookkeeping sweep
    never deletes on a failed read.
    """
    try:
        from longrun.agent import agents as agents_mod
        roster = agents_mod.REGISTRY.list() or {}
        return {str(a.get("id")) for a in (roster.get("agents") or [])
                if isinstance(a, dict) and a.get("id")}
    except Exception:  # noqa: BLE001 — an unreadable roster means "keep"
        return set()


def prune(days=None, now=None):
    """Reap the jobs that are FINISHED business; never touch work in flight.

    `days` overrides the configured window for this call (`forge.py jobs prune
    --days N`, a test's frozen clock); `None` = the config, and a config that
    cannot be read disables the age rule (never a silent default). `now` is the
    reference clock.

    Returns `{"ok", "deleted", "count", "kept", "retention_days", "cutoff"}` —
    `deleted` is the list of reaped ids in the order they were considered. A
    non-empty reap is ANNOUNCED (`jobs.pruned`, count + the first ids): the first
    boot of this rule reaped 23 records on the live home (jobs 123 → 100), and a
    bookkeeping sweep that deletes silently is not auditable.
    """
    jobs_mod = _jobs()
    window = retention_days() if days is None else float(days)
    if window is not None:
        try:
            window = float(window)
        except (TypeError, ValueError):
            window = None
    now = time.time() if now is None else float(now)
    cutoff = (now - window * 86400.0) if (window is not None and window > 0) else None
    alive = crew_alive()
    deleted = []
    for job in (jobs_mod.JOBS.list() or {}).get("jobs") or []:
        jid = str(job.get("id") or "")
        if not jid or str(job.get("status") or "") not in TERMINAL_STATUSES:
            continue
        crew = {str(a) for a in ([job.get("coordinator")] + list(job.get("agents") or []))
                if a}
        aged = cutoff is not None and float(
            job.get("ended") or job.get("created") or 0.0) < cutoff
        # `alive` empty = the roster could not be read: keep. Only an EMPTY
        # INTERSECTION on a read roster makes a job abandoned — and an empty
        # `crew` is exactly what `scrub_agent` leaves on a session delete.
        abandoned = bool(alive) and not (crew & alive)
        if not (aged or abandoned):
            continue
        if (jobs_mod.JOBS.delete(jid) or {}).get("ok"):
            deleted.append(jid)
    if deleted:
        try:
            from longrun.core import events as _events
            _events.publish("jobs.pruned", count=len(deleted), ids=deleted[:20],
                            retention_days=window, reason="retention")
        except Exception:  # noqa: BLE001 — an announcement never fails the sweep
            pass
    return {"ok": True, "deleted": deleted, "count": len(deleted),
            "kept": len((jobs_mod.JOBS.list() or {}).get("jobs") or []),
            "retention_days": window, "cutoff": round(cutoff, 3) if cutoff else None}
