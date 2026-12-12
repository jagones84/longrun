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

The exit is IDLE-SAFE (2026-12-04). A restart kills every running turn in every
session, so a caller must never guillotine ANOTHER session's work: the operator's
rule is `Never kill an agent turn` (AGENTS.md). Before exiting we read the durable
in-flight set (`core/inflight.snapshot()`); when a session OTHER than the requester
has a turn in flight the exit is DEFERRED until that set is empty (bounded by
`runtime.restart_idle_wait_secs`), while the ticket is already durable. The
requester's OWN turn is excluded: a self-restart still exits at once, and its
ticket resumes it. Measured defect this fixes: a parallel `telegram` merge-restart
killed the architect's in-flight turn three times (ledger 2026-12-04 23:15/23:22/23:27).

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


def _ledger(kind, **fields):
    try:
        from longrun.util import improve
        improve.ledger_add(kind, origin="harness", **fields)
    except Exception:  # noqa: BLE001
        pass


def _idle_wait_secs():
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
    # 2026-12-12 (operator, measured live): the inflight row is a REGISTRATION, not
    # proof of work. It has no TTL and no reaper, so a turn that ENDED (or a worker
    # that died) leaves a row that kept this waiter deferred until the 1800 s bound
    # expired — the operator was told `ok:true, deferred:true` and nothing more.
    # Measured: `telegram` had `session_active=False` / `turn_active=False` and its
    # last event was `run.metrics`, while its inflight row still blocked the restart.
    # The LIVE predicate is the authority; an unreadable one keeps the conservative
    # answer (a registration we cannot disprove is treated as running).
    try:
        from longrun.core import events
        running = {s for s in running if events.turn_active(s)}
    except Exception:  # noqa: BLE001 — fail closed: never kill an unproven turn
        pass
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


def _deferred_restart(path, sid, wait_secs):
    """Wait for the other sessions to go idle, then exit (bounded by `wait_secs`).

    The ticket is already durable; this only delays the exit, never cancels it.
    """
    deadline = time.time() + max(0.0, float(wait_secs or 0))
    while time.time() < deadline:
        if not _others_running(sid):
            break
        time.sleep(_POLL_SECS)
    forced = bool(_others_running(sid))
    # The ticket names the requester; if its turn already ENDED while we waited,
    # clear the name so boot does not spawn a continuation turn nobody needs
    # (`inflight.recover` still owns any turn the exit really interrupted).
    try:
        if sid:
            from longrun.core import inflight
            if sid not in (inflight.snapshot() or {}):
                t = _read(path) or {}
                if t.get("session_id"):
                    t["session_id"] = ""
                    fswrite.write_json(path, t)
    except Exception:  # noqa: BLE001
        pass
    _ledger("harness.restart_executed", session=sid, forced=forced)
    _arm_exit()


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
            _ledger("harness.restart_refused", session=sid,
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
    _ledger("harness.restart_scheduled", session=sid, reason=ticket["reason"])
    if dry_run:
        return {"ok": True, "ticket": ticket, "dry_run": True}
    wait = _idle_wait_secs()
    others = _others_running(sid) if wait > 0 else set()
    if others:
        # Another session is working: NEVER kill its turn. The ticket is durable,
        # so the restart lands at the next idle moment (or when the bound elapses).
        _ledger("harness.restart_deferred", session=sid, reason=ticket["reason"],
                running=sorted(others), wait_secs=wait)
        threading.Thread(target=_deferred_restart, args=(path, sid, wait),
                         daemon=True).start()
        # 2026-12-12 (operator): a deferred answer said NOTHING about when it lands.
        # The caller now learns the bound, so "wait" vs "force" is an informed choice.
        return {"ok": True, "ticket": ticket, "dry_run": False,
                "deferred": True, "running": sorted(others),
                "force_after": round(time.time() + wait, 3),
                "wait_secs": wait}
    _arm_exit()
    return {"ok": True, "ticket": ticket, "dry_run": False}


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
            # ONE resume owner: an interrupted turn is already recoverable, so
            # `inflight.recover` (which runs next) delivers the standard
            # continuation. Only a caller with no inflight record needs the
            # fallback turn below.
            try:
                from longrun.core import inflight as _inflight
                _running = sid in (_inflight.snapshot() or {})
            except Exception:  # noqa: BLE001
                _running = False
            if _running and (sess.get("interrupted") or {}):
                return {"resumed": True, "session_id": sid, "deferred": "inflight"}
            msgs = sess.get("messages") or []
            if msgs and (msgs[-1].get("meta") or {}).get("error_detail") == "interrupted-by-restart":
                msgs.pop()
            stores.append_message(
                sess,
                "assistant",
                "[Harness restart] Service restarted cleanly (%s). Continuing session." % reason,
                meta={"restart_resumed": True, "reason": reason},
            )
            cont_msg = (
                "[Harness restart] Warm restart complete (%s). "
                "Verify your changes and continue the active run." % reason
            )
            if spawn_turn:
                stores.append_message(
                    sess,
                    "user",
                    cont_msg,
                    meta={"restart_continuation": True, "reason": reason},
                )
                # 2026-12-12 (operator: "a goal shall not be paused by webui restart
                # and reload"): the continuation turn used to call `chat_once` WITHOUT
                # `goal_mode`, and that parameter defaults to False. With goal mode off
                # `_goal_end` returns early (`httpapi.py: "if not goal_mode: return
                # None"`), so no fresh verdict was recorded and the durable goal simply
                # dropped out of the loop — then the bar blamed a missing verifier.
                # A restart is TRANSPORT, never a decision: an ACTIVE goal stays in goal
                # mode across it, and a goal the operator PAUSED is not resurrected.
                _goal_active = False
                try:
                    from longrun.plan import goal as _goal_mod
                    _rec = _goal_mod.load(sid)
                    _goal_active = bool(_rec and _rec.get("status") == "active")
                except Exception:  # noqa: BLE001 — no readable record means no goal mode
                    _goal_active = False

                def _run_cont(_gm=_goal_active):
                    try:
                        from longrun.agent import agent as _ag
                        s2 = stores.load_session(sid)
                        if s2 is not None:
                            _ag.chat_once(s2, cont_msg, model=s2.get("model"),
                                          autonomous=True, goal_mode=_gm)
                    except Exception:  # noqa: BLE001
                        pass
                threading.Thread(target=_run_cont, daemon=True).start()
            return {"resumed": True, "session_id": sid, "reason": reason}
    except Exception:  # noqa: BLE001
        pass
    return {"resumed": False, "session_id": sid}
