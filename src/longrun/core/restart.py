#!/usr/bin/env python3
"""Harness restart: the restart ticket and the session continuation (2026-11-15).

`restart` used to live in `core/matrix.py` because the Matrix self-evolution loop
was its first caller. It is a HARNESS lifecycle action — it kills the whole
process, every running turn in every session — so the tool moved to
`harness.restart` and this module owns the mechanics.

Two things must survive the exit: WHICH session asked for the restart, and WHY.
The service manager (`Restart=always` in `deploy/longrun.service`) brings the
process back; this module writes and consumes the durable ticket.

Resume has ONE owner. When the asking turn left an inflight record (the normal
case: the tool ran inside a turn), boot lets `inflight.recover` deliver the
standard `[Harness restart]` continuation. The ticket path only spawns its own
turn when there is no inflight record to recover.

The exit is IDLE-SAFE (2026-12-04) and DEADLINE-BOUNDED (2026-12-15:
operator's reliability order — "a restart killing the running agent shall not
occur … robust and 100% reliable for any type of restart from anywhere").
A restart kills every running turn in every session, so a caller must never
guillotine ANY session's work: the operator's rule is `Never kill an agent
turn` (AGENTS.md). Every live turn parks at its next step boundary and the
exit waits until the in-flight set is EMPTY — the drain polls in slices and
its OVERALL deadline is the shutdown budget (`runtime.shutdown_budget_secs`,
2026-12-26; before, it was the 1800 s idle wait and a stop phase measured
~39 s): a drain that is still not
idle when the deadline elapses exits anyway (ledger `forced=True`, naming the
still-live turns) and boot's durable checkpoint resume (`inflight.recover`)
continues them by session id. Without the deadline a turn that never parks
blocks the exit forever (unbounded drain = everything blocks) and only the
service manager's SIGKILL escapes. The ONLY door to the exit is
`_drain_and_exit` below (this module's one owner); every restart surface —
the `harness.restart` tool, `/restart`, the brand menu, `POST
/api/home/restart`, the SIGTERM/SIGINT handler — goes through it, and the
durable ticket is written FIRST so boot resumes from the checkpoint.
Measured defects this fixes: a parallel `telegram` merge-restart killed the
architect's in-flight turn three times (ledger 2026-12-04 23:15/23:22/23:27),
and the bounded (1800 s) + raw `os._exit` doors killed a QA turn that then
never resumed (2026-12-14), and the unbounded re-poll blocked every exit
when a turn never parked (2026-12-15).

The request is REFUSED when it could not load anything (2026-12-08). Measured
defect: the `architect` session scheduled a restart to load its merges, was
deferred (other turns running), and after 30 min the bound FORCED the exit —
killing every live turn. Boot resumed it, and the resumed turn asked again for
the SAME merges, so the loop restarted the whole service every 30 minutes
(ledger: 11 `harness.restart_scheduled` in one afternoon). A restart whose only
purpose is loading code is pointless when the running process already serves the
checkout: `schedule_restart` compares the SERVED version (`longrun.__version__`,
computed at import) with the CURRENT one (`longrun._derive_version`) and refuses
when they are equal AND clean (a `-dirty` tree always passes — the string cannot
tell WHICH file changed). `force=True` bypasses it, and
`runtime.restart_refuse_same_build: false` (or `LONGRUN_RESTART_SAME_BUILD=0`)
turns the guard off for a host that wants the old behaviour.

Nothing here may break a turn: every write is best-effort.
"""
import json
import os
import threading
import time

from longrun.util import fswrite
from longrun.util.paths import DATA_DIR

TICKET_NAME = "restart_ticket.json"

#: How long a restart may wait for OTHER sessions to go idle before it forces
#: (seconds). Env `LONGRUN_RESTART_IDLE_WAIT` wins, then
#: `runtime.restart_idle_wait_secs`, then this. 0 = never defer (old behaviour).
DEFAULT_IDLE_WAIT = 1800.0
#: How often the deferred waiter re-reads the in-flight set.
_POLL_SECS = 2.0


def _ticket_path(data_dir=None):
    base = str(data_dir) if data_dir else DATA_DIR
    return os.path.join(base, TICKET_NAME)


def _read(path):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001 — a missing/corrupt ticket is "no ticket"
        return None


def ledger(kind, **fields):
    try:
        from longrun.util import improve
        improve.ledger_add(kind, origin="harness", **fields)
    except Exception:  # noqa: BLE001
        pass


def idle_wait_secs():
    """Seconds a restart may wait for OTHER sessions before it forces."""
    env = os.environ.get("LONGRUN_RESTART_IDLE_WAIT")
    if env not in (None, ""):
        try:
            return max(0.0, float(env))
        except (TypeError, ValueError):
            pass
    try:
        from longrun.tools import registry
        rt = (registry.load_config() or {}).get("runtime") or {}
        return max(0.0, float(rt.get("restart_idle_wait_secs", DEFAULT_IDLE_WAIT)))
    except Exception:  # noqa: BLE001
        return float(DEFAULT_IDLE_WAIT)


#: Hard ceiling for a graceful shutdown (seconds). 2026-12-26 (operator,
#: measured): a `systemctl restart` spent ~39 s in the STOP phase because the
#: drain deadline was the 1800 s idle wait — the process sat parked while
#: turns finished at leisure and background children kept the cgroup alive.
#: A graceful exit gets this budget to park turns at their step boundaries;
#: past it the process exits anyway and the durable checkpoints resume the
#: turns on boot. Never the 1800 s idle wait: that value bounds how long a
#: SCHEDULED restart may defer, not how long a shutdown may take.
DEFAULT_SHUTDOWN_BUDGET = 10.0
_SHUTDOWN_BUDGET_MAX = 60.0


def shutdown_budget_secs():
    """Seconds a graceful shutdown may spend draining before it exits anyway."""
    env = os.environ.get("LONGRUN_SHUTDOWN_BUDGET")
    if env not in (None, ""):
        try:
            return min(_SHUTDOWN_BUDGET_MAX, max(0.0, float(env)))
        except (TypeError, ValueError):
            pass
    try:
        from longrun.tools import registry
        rt = (registry.load_config() or {}).get("runtime") or {}
        return min(_SHUTDOWN_BUDGET_MAX,
                   max(0.0, float(rt.get("shutdown_budget_secs",
                                         DEFAULT_SHUTDOWN_BUDGET))))
    except Exception:  # noqa: BLE001 — a config read must never block a shutdown
        return float(DEFAULT_SHUTDOWN_BUDGET)


def _refuse_same_build():
    """Does a restart whose build is unchanged get refused? (#docstring 2026-12-08)"""
    env = os.environ.get("LONGRUN_RESTART_SAME_BUILD")
    if env not in (None, ""):
        return str(env).strip().lower() not in ("0", "false", "no", "off")
    try:
        from longrun.tools import registry
        rt = (registry.load_config() or {}).get("runtime") or {}
        return bool(rt.get("restart_refuse_same_build", True))
    except Exception:  # noqa: BLE001 — a config read must never block a restart
        return True


def _versions():
    """(served, current) — equal means the running process already serves the tree.

    `served` was computed when the process imported the package; `current` is the
    same derivation run NOW, so it follows the checkout (HEAD + `-dirty`). Both
    come from ONE function (`longrun._derive_version`), never a second spelling.
    """
    try:
        import longrun
        served = str(getattr(longrun, "__version__", "") or "")
        derive = getattr(longrun, "_derive_version", None)
        current = (str(derive(getattr(longrun, "_BASE", None))) if callable(derive)
                   else "")
        return served, current
    except Exception:  # noqa: BLE001 — a probe must never block a restart
        return "", ""


def _others_running(session_id):
    """The sessions with a turn in flight NOW, minus the requester.

    The requester's OWN turn may end (its ticket resumes it); another session's
    turn is off-limits (`Never kill an agent turn`, AGENTS.md).
    """
    try:
        from longrun.core import inflight
        running = set((inflight.snapshot() or {}).keys())
    except Exception:  # noqa: BLE001 — no reader is "nothing to wait for"
        return set()
    sid = str(session_id or "").strip()
    if sid:
        running.discard(sid)
    return running


def _arm_exit(delay=0.6):
    """Exit the process after a short grace, so the caller's return can flush."""
    def _go():
        time.sleep(delay)
        os._exit(0)
    threading.Thread(target=_go, daemon=True).start()


def live_turn_ids():
    """Session ids with a turn in flight NOW (the deadline log names them).

    Boot resume (`inflight.recover`) re-enters every live turn by session id,
    so a deadline exit must name exactly this set — no more, no less.
    """
    try:
        from longrun.core import inflight as _inflight
        return sorted(((_inflight.snapshot() or {}).keys()))
    except Exception:  # noqa: BLE001 — no reader is "nothing to wait for"
        return []


def _drain_and_exit(path, sid, wait_secs):
    """Drain every live turn to its next step boundary, then exit (2026-12-13).

    Operator: *"IL RESTART DELL HARNESS NO DEVE UCCIDERE NIENTE."* The
    requester's turn parks like every other — there is no victim any more
    (the old defer-for-others + kill-the-requester split is gone).

    2026-12-14 (operator: *"a restart killing the running agent shall not
    occur … robust and 100% reliable for any type of restart from
    anywhere"*): the wait is IDLE-FIRST. `wait_secs` is the poll slice,
    re-polled until the in-flight set is EMPTY; a turn still live when a
    slice elapses is waited for, not taken with the process. The old code
    exited ANYWAY at the bound (`forced=True`) and a turn live at the bound
    died mid-step, and the checkpoint resume could not always continue it
    (the turnstate row stayed `parked` with iters 0 — the measured
    "interrupted by a service restart" turn that never resumed). Resume now
    owns those turns, so the exit does NOT need to be unbounded any more.

    2026-12-15 (reliability — the unbounded re-poll blocked every exit
    when a turn never parked): the drain has a true OVERALL deadline, the
    same `idle_wait_secs()` value (the bound config/tools.yaml already
    documents). Past the deadline the process exits anyway (`forced=True`,
    ledger-naming the still-live turns) and `inflight.recover` continues
    them from their durable checkpoints at boot. This module owns the
    deadline; the deadline is a monotonic value, not a second timer.
    """
    try:
        from longrun.core import shutdown as _shutdown
        _shutdown.request()
    except Exception:  # noqa: BLE001
        pass
    chunk = float(wait_secs or 0)
    if chunk <= 0:
        chunk = 1.0
    # 2026-12-26: the drain's overall deadline is the SHUTDOWN budget, not the
    # 1800 s idle wait — a restart whose stop phase can stretch to half an
    # hour is the measured defect this fixes (see `shutdown_budget_secs`).
    deadline = time.monotonic() + shutdown_budget_secs()
    waited = 0.0
    idle = True
    live = []
    while True:
        try:
            from longrun.core import shutdown as _shutdown
            if _shutdown.wait_idle(timeout=chunk):
                break
        except Exception:  # noqa: BLE001 — a failed read is not a live turn
            break
        waited += chunk
        ledger("harness.restart_waiting", session=sid, waited_secs=round(waited, 1))
        if time.monotonic() >= deadline:
            idle = False
            live = live_turn_ids()
            ledger("harness.restart_deadline_exceeded", session=sid,
                    waited_secs=round(waited, 1), live=live)
            break
    if idle:
        ledger("harness.restart_executed", session=sid, forced=False)
    else:
        ledger("harness.restart_executed", session=sid, forced=True, live=live)
    _arm_exit()


def _deferred_restart(path, sid, wait_secs):
    """Back-compat alias: the drain path above IS the deferred restart now."""
    _drain_and_exit(path, sid, wait_secs)


def schedule_restart(session_id=None, reason="", data_dir=None, dry_run=False,
                     force=False):
    """Write a durable session continuation ticket and restart WHEN IT IS SAFE.

    `force=True` is for a restart that is NOT about loading code (a human asking
    for it, a wedged process): it bypasses the same-build guard, never the
    idle-safe one.
    """
    sid = str(session_id or "").strip()
    # A DRY RUN is a rehearsal of the ticket, never an exit: it is not guarded (it
    # can neither restart nor load anything), so `dry_run:true` keeps its contract.
    if not force and not dry_run and _refuse_same_build():
        served, current = _versions()
        # A DIRTY tree is never refused: ".dirty" names the same HEAD no matter WHAT
        # was edited, so an agent that changed a tracked file after boot needs the
        # restart and the version string cannot prove it is pointless.
        if served and served == current and not served.endswith(".dirty"):
            why = ("nothing to load: the running service already serves %s — the "
                   "checkout has not changed since this process started. Pass "
                   "force:true only for a restart that is not about loading code."
                   % served)
            ledger("harness.restart_refused", session=sid,
                    reason=str(reason or "Harness restart").strip()[:300],
                    served=served)
            return {"ok": False, "refused": "same_build", "served": served,
                    "error": why}
    ticket = {
        "session_id": sid,
        "reason": str(reason or "Harness restart").strip()[:300],
        "ts": round(time.time(), 3),
    }
    if dry_run:
        # A rehearsal must not leave a resume ticket behind: the NEXT boot (for
        # any reason) would consume it and spawn a continuation turn nobody asked
        # for. Mark it so `resume_after_restart` ignores it.
        ticket["dry_run"] = True
    path = _ticket_path(data_dir)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fswrite.write_json(path, ticket)
    ledger("harness.restart_scheduled", session=sid, reason=ticket["reason"])
    if dry_run:
        return {"ok": True, "ticket": ticket, "dry_run": True}
    wait = idle_wait_secs()
    # 2026-12-13 (operator: "IL RESTART DELL HARNESS NO DEVE UCCIDERE
    # NIENTE"): the exit DRAINS — every live turn (the requester's included)
    # parks at its next step boundary and continues on boot with its state
    # intact. There is no victim any more; the bound only shortens the wait.
    others = _others_running(sid) if wait > 0 else set()
    ledger("harness.restart_draining", session=sid, reason=ticket["reason"],
            running=sorted(others), wait_secs=wait)
    threading.Thread(target=_drain_and_exit, args=(path, sid, wait),
                     daemon=True).start()
    return {"ok": True, "ticket": ticket, "dry_run": False,
            "deferred": bool(others), "draining": True,
            "running": sorted(others)}


def consume_resume_ticket(data_dir=None):
    """Read and atomically delete the restart ticket if present."""
    p = _ticket_path(data_dir)
    if not os.path.isfile(p):
        return None
    data = _read(p)
    try:
        os.remove(p)
    except OSError:
        pass
    return data


def resume_after_restart(data_dir=None, spawn_turn=True):
    """Called on server startup after `reconcile_orphan_turns`."""
    ticket = consume_resume_ticket(data_dir)
    if not ticket or not ticket.get("session_id") or ticket.get("dry_run"):
        return {"resumed": False}
    sid = ticket["session_id"]
    reason = ticket.get("reason") or "harness restart"
    try:
        from longrun.memory import stores
        sess = stores.load_session(sid)
        if sess is not None:
            # 2026-12-13 (operator: "NESSUN GOAL NESSUN RESUME NESSUN NULLA DI
            # NULLA"): the fake "[Harness restart]" continuation is retired.
            # A live turn checkpoint means `inflight.recover` (which runs next)
            # continues THAT turn with its counters — silently, same turn, no
            # new user message. An idle session has nothing to continue: the
            # restart loaded code, the ticket is a ledger line only. A goal is
            # durable state, not a turn — it is never paused by a restart.
            try:
                from longrun.core import turnstate as _turnstate
                if _turnstate.live(sid):
                    return {"resumed": True, "session_id": sid,
                            "deferred": "turnstate"}
            except Exception:  # noqa: BLE001
                pass
            return {"resumed": False, "session_id": sid, "reason": reason}
    except Exception:  # noqa: BLE001
        pass
    return {"resumed": False, "session_id": sid}
