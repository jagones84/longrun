"""Routines — agents that wake on a schedule (Paperclip-style heartbeats).

A routine binds an AGENT (AX) to an AIM (a delegation brief — NOT the durable
`/goal` objective of `plan/goal.py`) and a cadence: every N seconds the harness
wakes the agent by running the aim as a normal turn on its session. This is what
lets a team keep producing while no human is watching a terminal.

A single daemon scheduler thread (started by the server) checks for due routines and
dispatches each one in its own thread, so a slow turn never stalls the timer. Every
fired routine respects the agent's daily budget (`agents.AgentRegistry.charge`).

Storage: ``LONGRUN_ROUTINES_FILE`` (default ``data/routines.json``).
"""
import os
import threading
import time

from longrun.util.fswrite import read_registry, retract_seq, write_json
from longrun.util import paths
from longrun.util.paths import REPO_ROOT as REPO

_LOCK = threading.RLock()
# v1452: routine ids whose fired turn is STILL in flight. `tick` skips a due
# routine that is already running (self-overlap) OR whose agent's session is busy
# with any other turn, instead of queuing behind the blocking turn lock.
_INFLIGHT: set[str] = set()
_INFLIGHT_LOCK = threading.Lock()
ROUTINES_FILE = (os.environ.get("LONGRUN_ROUTINES_FILE")
                 or os.path.join(paths.DATA_DIR, "routines.json"))
MIN_EVERY = 30
DEFAULT_TICK = 20


def aim_of(rec):
    """The routine's delegation BRIEF (an AIM) — the `aim` field, or the legacy `goal`.

    2026-11-28 (operator): the routine brief is an AIM; the durable, verified
    per-session objective is the GOAL (`plan/goal.py`). The stored field is `aim`;
    routines written before the rename carry `goal`, so every reader goes through here.
    """
    if not isinstance(rec, dict):
        return ""
    return str(rec.get("aim") or rec.get("goal") or "").strip()


def readable_routine(rec):
    """A COPY of a routine that speaks ONE name: `aim` (the delegation brief).

    2026-11-28: the read model exposes `aim`; a legacy `goal` key is projected onto
    it and dropped, so every consumer sees one name for one fact.
    """
    if not isinstance(rec, dict):
        return rec
    out = dict(rec)
    out["aim"] = aim_of(rec)
    out.pop("goal", None)
    return out


def _load():
    return read_registry(ROUTINES_FILE, routines={}, seq=0)


def _save(d):
    write_json(ROUTINES_FILE, d)
    # JAG-532: the only writer of the routines file also announces the change, so
    # Orbit and any other view follow the EVENT instead of polling a stale list.
    try:
        from longrun.core.events import publish
        publish("routines.updated", routines=len(d.get("routines") or {}))
    except Exception:  # noqa: BLE001 — an event must never block a write
        pass


def _run_agent(session_id, aim, model=None):
    """Run the aim as one real turn on the agent's session (jobs shares this path)."""
    from longrun.orchestrate import jobs as jobs_mod
    return jobs_mod.JOBS._run_agent(session_id, aim, model=model)


# v659: ONE reading of the two spellings of the switch. A caller that sent
# `disabled: true` got an ENABLED routine — the key was simply unknown, so the
# default (True) applied (operator: "routine disabled:true ignorato (enabled:true)").
def _enabled_arg(enabled=None, disabled=None, default=True):
    if enabled is None and disabled is None:
        return bool(default)
    if enabled is None:
        return not bool(disabled)
    return bool(enabled)


def _canonical_agent(agent):
    """(ok, canonical A-id) — or (False, error). Store the AGENT id, never a session.

    v659: `create` stored whatever the caller typed, so a routine bound by SESSION
    id was invisible to every view that compares agent ids (operator: "list -> 0
    while get saw R1"). The whole board compares one id-space: the agent id.
    """
    aid = str(agent or "").strip()
    if not aid:
        return False, "agent required"
    try:
        from longrun.agent import agents as agents_mod
        a = agents_mod.REGISTRY.resolve(aid)
    except Exception:  # noqa: BLE001 — a missing roster must not block a write
        return True, aid
    if not a:
        return False, "unknown agent (designate it first)"
    return True, str(a.get("id") or aid)


class RoutineRegistry:
    """Create, list, enable/disable and fire routines."""

    def list(self):
        with _LOCK:
            d = _load()
        rows = [readable_routine(r) for r in
                sorted(d["routines"].values(), key=lambda r: r.get("n", 0))]
        return {"routines": rows, "seq": d["seq"], "count": len(rows)}

    def get(self, rid):
        with _LOCK:
            rec = _load()["routines"].get(str(rid))
        return readable_routine(rec) if rec else None

    def create(self, agent, aim, every_seconds, enabled=None, model=None, disabled=None):
        ok, aid = _canonical_agent(agent)
        if not ok:
            return {"ok": False, "error": aid}
        aim = (aim or "").strip()
        if not aim:
            return {"ok": False, "error": "aim required"}
        try:
            every = int(every_seconds)
        except (TypeError, ValueError):
            every = 0
        if every < MIN_EVERY:
            return {"ok": False, "error": "every_seconds must be >= %d" % MIN_EVERY}
        # v659: `enabled=None` (not True) so "not provided" stays distinguishable —
        # with a `True` default the `disabled:true` spelling was overruled by it.
        on = _enabled_arg(enabled, disabled, default=True)
        with _LOCK:
            d = _load()
            d["seq"] += 1
            now = time.time()
            rec = {"id": "R%d" % d["seq"], "n": d["seq"], "agent": aid, "aim": aim,
                   "model": model, "every_seconds": every, "enabled": on,
                   "created": round(now, 3), "last_run": None,
                   "next_run": round(now + every, 3), "runs": 0}
            d["routines"][rec["id"]] = rec
            _save(d)
        return {"ok": True, "routine": rec}

    def update(self, rid, agent=None, aim=None, every_seconds=None, enabled=None,
               model=None, disabled=None):
        """JAG-536: edit a routine in place. Only the fields passed are touched, so
        the deck can re-target the agent, rewrite the aim, change the cadence or
        flip the switch without delete-then-recreate (which lost ``runs``/``last_run``
        and reset the id)."""
        rid = str(rid or "")
        # v659: an unknown key (or an empty patch) used to answer ok=True and change
        # NOTHING — a silent no-op (operator: "routines.update no-op silenzioso").
        # Say what is acceptable instead.
        if all(v is None for v in (agent, aim, every_seconds, enabled, disabled, model)):
            return {"ok": False,
                    "error": ("nothing to update — pass at least one of: agent, aim, "
                              "every_seconds, enabled (or disabled), model")}
        with _LOCK:
            d = _load()
            rec = d["routines"].get(rid)
            if not rec:
                return {"ok": False, "error": "routine not found"}
            if agent is not None:
                ok, aid = _canonical_agent(agent)
                if not ok:
                    return {"ok": False, "error": aid}
                rec["agent"] = aid
            if aim is not None:
                g = str(aim).strip()
                if not g:
                    return {"ok": False, "error": "aim required"}
                rec["aim"] = g
                rec.pop("goal", None)   # one name for one fact: migrate the old key
            if every_seconds is not None:
                try:
                    every = int(every_seconds)
                except (TypeError, ValueError):
                    every = 0
                if every < MIN_EVERY:
                    return {"ok": False, "error": "every_seconds must be >= %d" % MIN_EVERY}
                rec["every_seconds"] = every
                if rec.get("enabled"):
                    rec["next_run"] = round(time.time() + every, 3)
            if enabled is not None or disabled is not None:
                rec["enabled"] = _enabled_arg(enabled, disabled)
                if rec["enabled"]:
                    rec["next_run"] = round(time.time() + int(rec.get("every_seconds") or MIN_EVERY), 3)
            if model is not None:
                rec["model"] = str(model).strip() or None
            _save(d)
            return {"ok": True, "routine": rec}

    def delete_for_agent(self, agent):
        """JAG-314: drop every routine bound to a released/deleted agent."""
        agent = str(agent or "")
        with _LOCK:
            d = _load()
            victims = [rid for rid, rec in d["routines"].items() if rec.get("agent") == agent]
            for rid in victims:
                d["routines"].pop(rid, None)
            if victims:
                retract_seq(d, "routines")
                _save(d)
            return victims

    def delete(self, rid):
        with _LOCK:
            d = _load()
            rec = d["routines"].pop(str(rid), None)
            if rec:
                retract_seq(d, "routines")
                _save(d)
        return {"ok": True, "deleted": rec["id"] if rec else None}

    def set_enabled(self, rid, enabled):
        with _LOCK:
            d = _load()
            r = d["routines"].get(str(rid))
            if not r:
                return {"ok": False, "error": "routine not found"}
            r["enabled"] = bool(enabled)
            if r["enabled"]:
                r["next_run"] = round(time.time() + int(r.get("every_seconds") or MIN_EVERY), 3)
            _save(d)
            return {"ok": True, "routine": r}

    def due(self, now=None):
        now = time.time() if now is None else now
        with _LOCK:
            d = _load()
        return [r for r in d["routines"].values()
                if r.get("enabled") and (r.get("next_run") or 0) <= now]

    def _mark(self, rid, ts):
        with _LOCK:
            d = _load()
            r = d["routines"].get(str(rid))
            if not r:
                return
            r["last_run"] = round(ts, 3)
            r["runs"] = r.get("runs", 0) + 1
            r["next_run"] = round(ts + int(r.get("every_seconds") or MIN_EVERY), 3)
            _save(d)

    def _reschedule(self, rid, ts):
        """Advance `next_run` WITHOUT counting a run — a SKIPPED cycle (v1452).

        Used when a routine is due but cannot start: its agent's session is busy,
        or its own previous fire is still in flight. `skips`/`last_skip` record
        the reason so it is inspectable; `runs`/`last_run` stay untouched.
        """
        with _LOCK:
            d = _load()
            r = d["routines"].get(str(rid))
            if not r:
                return
            r["last_skip"] = round(ts, 3)
            r["skips"] = r.get("skips", 0) + 1
            r["next_run"] = round(ts + int(r.get("every_seconds") or MIN_EVERY), 3)
            _save(d)

    @staticmethod
    def _session_of(agent):
        try:
            from longrun.agent import agents as agents_mod
            return str((agents_mod.REGISTRY.resolve(agent) or {}).get("session") or "") or None
        except Exception:  # noqa: BLE001 — a roster must not block the heartbeat
            return None

    @staticmethod
    def _busy(sid):
        try:
            from longrun.core import events
            return bool(events.turn_active(sid))
        except Exception:  # noqa: BLE001 — a liveness probe must not break the tick
            return False

    def tick(self, now=None):
        """Fire every due routine (each in its own thread). Returns a dispatch log.

        v1452 (Paperclip-parity concurrency policy): a due routine whose turn is
        STILL in flight, or whose agent session is BUSY with any other turn, is
        SKIPPED and rescheduled for its next cycle. The session turn lock is a
        BLOCKING acquire, so firing anyway would queue the wake BEHIND the running
        turn and — at a cadence shorter than the turn — stack identical turns
        (runaway spend; a session that never looks idle). SKIP, not catch-up.
        """
        now = time.time() if now is None else now
        out = []
        for r in self.due(now):
            rid = r["id"]
            with _INFLIGHT_LOCK:
                already = rid in _INFLIGHT
            if already or self._busy(self._session_of(r.get("agent"))):
                self._reschedule(rid, time.time())
                out.append({"routine": rid, "agent": r["agent"], "state": "busy-skip"})
                continue
            try:
                from longrun.agent import agents as agents_mod
                if not agents_mod.REGISTRY.charge(r["agent"]):
                    self._mark(rid, time.time())
                    out.append({"routine": rid, "agent": r["agent"], "state": "budget-skip"})
                    continue
            except Exception:  # noqa: BLE001
                pass
            with _INFLIGHT_LOCK:
                _INFLIGHT.add(rid)
            self._mark(rid, time.time())
            threading.Thread(target=self._fire, args=(r,), daemon=True,
                             name="routine-" + rid).start()
            out.append({"routine": rid, "agent": r["agent"], "state": "dispatched"})
        return out

    def _fire(self, r):
        try:
            from longrun.agent import agents as agents_mod
            a = agents_mod.REGISTRY.resolve(r["agent"]) or {}
            sid = a.get("session")
            if sid:
                _run_agent(sid, aim_of(r), model=r.get("model"))
            _report(True)
        except Exception as exc:  # noqa: BLE001 — a routine must not kill the tick
            _report(False, "routine %s: %s" % (r.get("id"), exc))
        finally:
            with _INFLIGHT_LOCK:
                _INFLIGHT.discard(r.get("id"))


REGISTRY = RoutineRegistry()
_SCHED = {"thread": None}


def _report(ok, error=""):
    """Tell the health board how the scheduler/routine path is doing (2026-11-06)."""
    try:
        from longrun.core import health
        health.BOARD.report("routines", ok, error)
    except Exception:  # noqa: BLE001 — health is additive, never fatal
        pass


def start_scheduler(interval=DEFAULT_TICK):
    """Start the single heartbeat thread (idempotent). Called by the server on boot."""
    if _SCHED["thread"] and _SCHED["thread"].is_alive():
        return _SCHED["thread"]

    def loop():
        while True:
            try:
                REGISTRY.tick()
                _report(True)
            except Exception as exc:  # noqa: BLE001 — the heartbeat never dies
                _report(False, "tick: %s" % exc)
            time.sleep(max(5, int(interval)))

    t = threading.Thread(target=loop, daemon=True, name="routines")
    _SCHED["thread"] = t
    t.start()
    return t

