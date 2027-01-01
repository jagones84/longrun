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
import datetime
import os
import threading
import time

from longrun.util.fswrite import free_number, read_registry, retract_seq, write_json
from longrun.util import paths
from longrun.util.paths import REPO_ROOT as REPO

_LOCK = threading.RLock()
# v1452: routine ids whose fired turn is STILL in flight. `tick` skips a due
# routine that is already running (self-overlap) OR whose agent's session is busy
# with any other turn, instead of queuing behind the blocking turn lock.
_INFLIGHT: set[str] = set()
_INFLIGHT_LOCK = threading.Lock()
ROUTINES_FILE = paths.registry_file("LONGRUN_ROUTINES_FILE", "routines.json")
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


def run_in_resident(rec):
    """Whether the routine's rounds run INSIDE its agent's own session.

    2027-01-01 (operator): the default stays the W4 detached fire
    (`routine-<rid>` + typed handoff). A routine whose record carries
    `run_in: "resident"` opts OUT of the detachment: its rounds run as turns
    on the agent's resolved session. For a resident-role routine (the
    Janitor, `autodebug-janitor`) that session IS the role's home, so the
    round log accumulates in the one transcript the operator inspects
    instead of scattering across per-routine shells. A fire that finds the
    session busy neither steers nor spawns: the turn waits on the session
    turn lock inside `run_agent` (the same serialisation jobs share), so
    the round lands as a later turn in the same session.
    """
    if not isinstance(rec, dict):
        return False
    return str(rec.get("run_in") or "").strip().lower() == "resident"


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
    # feat/automation-task-dialog (Trae parity): a human task name for the
    # Edit Automation Task modal. Old rows predate it — default to "".
    if not isinstance(out.get("name"), str):
        out["name"] = str(out.get("name") or "") if out.get("name") else ""
    return out


# --------------------------------------------------------------- cron ------
# v1453: an optional CRON cadence (`minute hour day-of-month month day-of-week`)
# so a routine can say "daily at 08:00" instead of a drifting "every 86400s".
# Times are the HOST's local clock (the same one the scheduler ticks on).
# Each field is `*`, a value, a range `a-b`, a step `*/n` or `a-b/n`, or a comma
# list of those. day-of-week is 0-6 with Sunday = 0 (7 is accepted as Sunday). If
# BOTH day-of-month and day-of-week are restricted, a day matches when EITHER does
# (standard cron).
def _cron_field(spec, lo, hi, *, sunday_fold=False):
    out: set[int] = set()
    for part in str(spec).split(","):
        part = part.strip()
        if not part:
            raise ValueError("cron: empty field item")
        step = 1
        if "/" in part:
            part, _, raw_step = part.partition("/")
            try:
                step = int(raw_step)
            except ValueError:
                raise ValueError("cron: bad step %r" % raw_step)
            if step < 1:
                raise ValueError("cron: step must be >= 1")
        if part == "*":
            a, b = lo, hi
        elif "-" in part:
            a_s, _, b_s = part.partition("-")
            try:
                a, b = int(a_s), int(b_s)
            except ValueError:
                raise ValueError("cron: bad range %r" % part)
        else:
            try:
                a = b = int(part)
            except ValueError:
                raise ValueError("cron: bad value %r" % part)
        if a > b or a < lo or b > hi:
            raise ValueError("cron: %r out of range %d-%d" % (part, lo, hi))
        for v in range(a, b + 1, step):
            out.add(0 if (sunday_fold and v == 7) else v)
    return out


def parse_cron(expr):
    """Parse a 5-field cron into its matching sets; raise ValueError if malformed."""
    parts = str(expr or "").split()
    if len(parts) != 5:
        raise ValueError("cron needs 5 fields: minute hour day-of-month month day-of-week")
    return {
        "raw": " ".join(parts),
        "min": _cron_field(parts[0], 0, 59),
        "hour": _cron_field(parts[1], 0, 23),
        "dom": _cron_field(parts[2], 1, 31),
        "mon": _cron_field(parts[3], 1, 12),
        "dow": _cron_field(parts[4], 0, 7, sunday_fold=True),
        "dom_any": parts[2].strip() == "*",
        "dow_any": parts[4].strip() == "*",
    }


def _cron_day_ok(c, day):
    """Does a `datetime.date` match the month/day fields (dom/dow OR semantics)?"""
    if day.month not in c["mon"]:
        return False
    dom_ok = day.day in c["dom"]
    dow_ok = (day.weekday() + 1) % 7 in c["dow"]   # date.weekday Mon=0 -> cron Sun=0
    if c["dom_any"]:
        return dow_ok
    if c["dow_any"]:
        return dom_ok
    return dom_ok or dow_ok


def cron_next(expr, after_ts, limit_days=1460):
    """The next LOCAL unix time STRICTLY after ``after_ts`` matching ``expr``.

    ``None`` when nothing matches within ``limit_days`` (e.g. `0 0 30 2 *`), which
    the caller rejects. The default covers a leap cycle, so `0 0 29 2 *` (Feb 29)
    is found.
    """
    c = parse_cron(expr)
    lt = time.localtime(int(after_ts))
    day = datetime.date(lt.tm_year, lt.tm_mon, lt.tm_mday)
    hours = sorted(c["hour"])
    mins = sorted(c["min"])
    for _ in range(int(limit_days) + 1):
        if _cron_day_ok(c, day):
            for h in hours:
                for mi in mins:
                    ts = time.mktime((day.year, day.month, day.day, h, mi, 0, 0, 0, -1))
                    if ts > after_ts:
                        return float(ts)
        day = day + datetime.timedelta(days=1)
    return None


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


def run_agent(session_id, aim, model=None, plan_only=False):
    """Run the aim as one real turn on the GIVEN session; return its prose reply.

    W4: routines call this with a DETACHED per-routine session (`routine-<rid>`),
    never the agent's own session — so a busy agent never blocks a fire, and the
    result returns as a typed `handoff` (see ``RoutineRegistry._fire``). Jobs
    share this path on their worker sessions. ONE exception (2027-01-01,
    operator): a routine with `run_in: "resident"` passes the agent's OWN
    session here — its rounds are turns in that session (see
    ``run_in_resident``); the session turn lock serialises them behind any
    live turn instead of steering it.

    2026-12-02: ``plan_only=True`` runs an ADVISORY turn — dispatch, subagents and
    mutating tools are refused by the harness (``agent.PLAN_ONLY_TOOLS``). It has
    ONE caller: the webhook ``triage`` inlet (``core/webhooks.py``), EXEMPT from
    point 4 by design — an external event must be JUDGED and RECOMMENDED on the
    agent's OWN session (an in-session advisory), never run detached.
    """
    from longrun.orchestrate import jobs as jobs_mod
    return jobs_mod.JOBS._run_agent(session_id, aim, model=model, plan_only=plan_only)


# 43d9654c1039: ONE reading of the two spellings of the switch. A caller that sent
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

    43d9654c1039: `create` stored whatever the caller typed, so a routine bound by SESSION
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

    @staticmethod
    def _next_run(rec, ts):
        """The next fire time from ``ts``: the CRON slot, else ``ts + every_seconds``.

        One owner for "when does this routine fire next", used by create, update,
        set_enabled, _mark and _reschedule, so the cron and interval cadences can
        never drift apart.
        """
        cron = rec.get("cron")
        if cron:
            nxt = cron_next(cron, ts)
            if nxt:
                return round(nxt, 3)
            return round(ts + 86400, 3)   # unreachable for a validated cron; a safe floor
        return round(ts + int(rec.get("every_seconds") or MIN_EVERY), 3)

    def create(self, agent, aim, every_seconds=None, enabled=None, model=None, disabled=None,
               cron=None, name=None):
        ok, aid = _canonical_agent(agent)
        if not ok:
            return {"ok": False, "error": aid}
        aim = (aim or "").strip()
        if not aim:
            return {"ok": False, "error": "aim required"}
        cron = str(cron).strip() or None if cron is not None else None
        if cron:
            # Validate NOW: a cron that never matches (e.g. `0 0 30 2 *`) is refused,
            # not accepted and silently never fired.
            try:
                if cron_next(cron, time.time()) is None:
                    return {"ok": False, "error": "cron never matches: %s" % cron}
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
            every = None
        else:
            try:
                every = int(every_seconds)
            except (TypeError, ValueError):
                every = 0
            if every < MIN_EVERY:
                return {"ok": False,
                        "error": "every_seconds must be >= %d (or pass a cron)" % MIN_EVERY}
        # 43d9654c1039: `enabled=None` (not True) so "not provided" stays distinguishable —
        # with a `True` default the `disabled:true` spelling was overruled by it.
        on = _enabled_arg(enabled, disabled, default=True)
        with _LOCK:
            d = _load()
            # 2026-12-27 (operator): lowest free number, not `seq + 1` — a
            # deleted routine gives its number back (fswrite.free_number).
            d["seq"] = free_number(d, "routines")
            now = time.time()
            rec = {"id": "R%d" % d["seq"], "n": d["seq"], "agent": aid, "aim": aim,
                   "name": str(name or "").strip()[:80],
                   "model": model, "every_seconds": every, "cron": cron, "enabled": on,
                   "created": round(now, 3), "last_run": None, "next_run": 0.0, "runs": 0}
            rec["next_run"] = self._next_run(rec, now)
            d["routines"][rec["id"]] = rec
            _save(d)
        return {"ok": True, "routine": rec}

    def update(self, rid, agent=None, aim=None, every_seconds=None, enabled=None,
               model=None, disabled=None, cron=None, name=None):
        """JAG-536: edit a routine in place. Only the fields passed are touched, so
        the deck can re-target the agent, rewrite the aim, change the cadence or
        flip the switch without delete-then-recreate (which lost ``runs``/``last_run``
        and reset the id)."""
        rid = str(rid or "")
        # 43d9654c1039: an unknown key (or an empty patch) used to answer ok=True and change
        # NOTHING — a silent no-op (operator: "routines.update no-op silenzioso").
        # Say what is acceptable instead.
        if all(v is None for v in (agent, aim, every_seconds, enabled, disabled, model, cron, name)):
            return {"ok": False,
                    "error": ("nothing to update — pass at least one of: agent, aim, "
                              "every_seconds, cron, enabled (or disabled), model, name")}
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
            if cron is not None:
                cx = str(cron).strip()
                if cx:
                    try:
                        if cron_next(cx, time.time()) is None:
                            return {"ok": False, "error": "cron never matches: %s" % cx}
                    except ValueError as exc:
                        return {"ok": False, "error": str(exc)}
                    rec["cron"] = cx
                    rec["every_seconds"] = None       # one cadence at a time
                else:
                    # Clearing cron falls back to the interval cadence — which must exist.
                    if not rec.get("every_seconds"):
                        return {"ok": False,
                                "error": "clearing cron needs every_seconds (>= %d)" % MIN_EVERY}
                    rec["cron"] = None
                if rec.get("enabled"):
                    rec["next_run"] = self._next_run(rec, time.time())
            if every_seconds is not None:
                try:
                    every = int(every_seconds)
                except (TypeError, ValueError):
                    every = 0
                if every < MIN_EVERY:
                    return {"ok": False, "error": "every_seconds must be >= %d" % MIN_EVERY}
                rec["every_seconds"] = every
                rec["cron"] = None                    # one cadence at a time
                if rec.get("enabled"):
                    rec["next_run"] = self._next_run(rec, time.time())
            if enabled is not None or disabled is not None:
                rec["enabled"] = _enabled_arg(enabled, disabled)
                if rec["enabled"]:
                    rec["next_run"] = self._next_run(rec, time.time())
            if model is not None:
                rec["model"] = str(model).strip() or None
            if name is not None:
                rec["name"] = str(name).strip()[:80]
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
                r["next_run"] = self._next_run(r, time.time())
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
            r["next_run"] = self._next_run(r, ts)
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
            r["next_run"] = self._next_run(r, ts)
            _save(d)

    @staticmethod
    def _session_of(agent):
        try:
            from longrun.agent import agents as agents_mod
            return str((agents_mod.REGISTRY.resolve(agent) or {}).get("session") or "") or None
        except Exception:  # noqa: BLE001 — a roster must not block the heartbeat
            return None

    def tick(self, now=None):
        """Fire every due routine (each in its own thread). Returns a dispatch log.

        W4 (orchestrator protocol): a due routine is ALWAYS dispatched — it runs
        in its OWN detached session, so an agent session busy with the operator
        never blocks it. The old "busy session -> skip and reschedule" branch is
        DELETED: its whole purpose was dodging the in-session collision that no
        longer exists, and a skipped-because-busy routine silently dropped a
        cycle. The only skip left is SELF-overlap: this routine is already in
        flight, so its next slot waits (never two identical runs at once).
        """
        now = time.time() if now is None else now
        out = []
        for r in self.due(now):
            rid = r["id"]
            with _INFLIGHT_LOCK:
                already = rid in _INFLIGHT
            if already:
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
        """Run the routine in a FRESH, detached session, then hand the result off.

        W4 (orchestrator protocol, point 4): a routine never runs INSIDE its
        agent's own session — that session may be busy with the operator's turn,
        and today's version queued the routine behind it (or skipped it). The fire
        now runs on a dedicated per-routine session (`routine-<rid>`, created on
        first use) so the origin session stays free; on completion the reply is
        delivered to the origin session as a typed `handoff` event (busy ->
        observation, idle -> turn + applied record; see `util.inbox.deliver`).

        Resident exception (2027-01-01, operator): a routine carrying
        `run_in: "resident"` fires on the agent's OWN session instead — the
        round is a turn in the resident transcript, serialised behind any
        live turn by the session turn lock, and no handoff is delivered (the
        session already holds the round; a self-handoff would duplicate it
        as a second turn). The tombstone re-admit below covers the resident
        id exactly as it covers `routine-<rid>`.
        """
        rid = str(r.get("id") or "")
        try:
            from longrun.agent import agents as agents_mod
            a = agents_mod.REGISTRY.resolve(r["agent"]) or {}
            origin = a.get("session")
            aim = aim_of(r)
            if not aim:
                _report(False, "routine %s: no aim" % rid)
                return
            resident = run_in_resident(r) and bool(origin)
            run_sid = origin if resident else "routine-%s" % rid
            # 2026-12-31 (autodebug 20261231-0430-bfd5e48fdc50): a bulk
            # `delete-sessions` over the No-team bucket tombstoned `routine-*`,
            # and `get_or_create_session` answers a TOMBSTONED id with a fresh
            # random session instead of the documented `routine-<rid>` — so
            # every fire orphaned a brand-new teamless session. Re-admit the
            # per-routine id here, the same way the residents do
            # (`architect._ensure_resident_record`). In resident mode run_sid
            # IS the resident session: the same re-admit re-points the round
            # at it instead of orphaning the round onto a random session.
            try:
                from longrun.memory import stores as _stores
                with _stores.deleted_lock:
                    if run_sid in _stores.DELETED_SESSIONS:
                        _stores.DELETED_SESSIONS.discard(run_sid)
                        _stores.persist_tombstones()
            except Exception:  # noqa: BLE001 — a store probe must never kill a fire
                pass
            reply = run_agent(run_sid, aim, model=r.get("model")) or ""
            if not reply.strip():
                # A fire that produced NOTHING — a drain-parked turn (the loop
                # returns the park stub, agent.py `parked_by_shutdown`) or a
                # budget refusal — must never wake the origin session with a
                # content-free handoff turn: the session
                # re-does work the round already finished (2026-12-31, autodebug
                # 20261231-0409-bfd5e48fdc50). Give the cycle back instead.
                self._reschedule(rid, time.time())
                _report(False, "routine %s produced no reply — cycle rescheduled"
                        % rid)
                return
            if origin and not resident:
                # Detached fires hand the result back; a resident round is
                # already IN the origin session — no self-handoff.
                from longrun.util import inbox as inbox_mod
                body = "[routine %s] %s" % (rid, reply.strip())
                _res = inbox_mod.deliver(
                    origin, body, kind="handoff",
                    sender={"type": "routine", "id": rid},
                    payload={"routine": rid, "status": "done", "text": body})
                if not _res.get("ok"):
                    _report(False, "routine %s handoff denied: %s"
                            % (rid, _res.get("error") or "delivery refused"))
            _report(True)
        except Exception as exc:  # noqa: BLE001 — a routine must not kill the tick
            _report(False, "routine %s: %s" % (r.get("id"), exc))
        finally:
            with _INFLIGHT_LOCK:
                _INFLIGHT.discard(r.get("id"))

    def run_now(self, rid):
        """Fire ONE routine immediately, on demand (v1454 — the API trigger).

        A routine was wake-on-cadence only; the operator (or a script) had no way
        to say "run it now" — the third trigger Paperclip's routines carry beside
        cron and webhook. It goes through the SAME guards as a scheduled fire: the
        agent's daily budget, and SELF-overlap (never two identical runs at once).
        A busy agent session is NOT a guard any more (W4): the routine runs in its
        own detached session and hands the result back, so a manual trigger can
        never stack turns on the agent's session. A `run_in: resident` routine
        is the exception: the trigger lands on the agent's own session as a
        turn queued behind the session lock (never a steer). Returns a small
        log; the actual turn runs on a daemon thread.
        """
        rid = str(rid or "")
        with _LOCK:
            rec = _load()["routines"].get(rid)
        if not rec:
            return {"ok": False, "error": "routine not found"}
        if not rec.get("enabled"):
            return {"ok": False, "state": "disabled",
                    "error": "routine is paused — enable it first"}
        sid = self._session_of(rec.get("agent"))
        if not sid:
            return {"ok": False, "state": "no-session",
                    "error": "the routine's agent has no session"}
        if not aim_of(rec):
            return {"ok": False, "state": "no-aim", "error": "routine has no aim"}
        try:
            from longrun.agent import agents as agents_mod
            if not agents_mod.REGISTRY.charge(rec["agent"]):
                return {"ok": False, "state": "budget-skip",
                        "error": "the agent is over its daily budget"}
        except Exception:  # noqa: BLE001 — a broken roster must not block a manual run
            pass
        with _INFLIGHT_LOCK:
            running = rid in _INFLIGHT
        if running:
            return {"ok": False, "state": "busy-skip",
                    "error": "the routine is already running"}
        with _INFLIGHT_LOCK:
            _INFLIGHT.add(rid)
        self._mark(rid, time.time())     # a real run: counts, and advances the slot
        threading.Thread(target=self._fire, args=(rec,), daemon=True,
                         name="routine-" + rid).start()
        _publish_routine("routines.ran", routine=rid, agent=rec.get("agent"), by="on-demand")
        return {"ok": True, "state": "dispatched", "routine": rid,
                "agent": rec.get("agent")}


REGISTRY = RoutineRegistry()
# 9b44f31c1854: `stop` is the cooperative stop signal for the heartbeat; the loop waits on
# it (not `time.sleep`) so a shutdown wakes it immediately instead of after a tick.
SCHED = {"thread": None, "stop": None}


def _report(ok, error=""):
    """Tell the health board how the scheduler/routine path is doing (2026-11-06)."""
    try:
        from longrun.core import health
        health.BOARD.report("routines", ok, error)
    except Exception:  # noqa: BLE001 — health is additive, never fatal
        pass


def _publish_routine(kind, **data):
    """Announce a routine event on the feed; the feed must never break a run."""
    try:
        from longrun.core.events import publish
        publish(kind, **data)
    except Exception:  # noqa: BLE001 — an event is never fatal
        pass


def start_scheduler(interval=DEFAULT_TICK):
    """Start the single heartbeat thread (idempotent). Called by the server on boot."""
    if SCHED["thread"] and SCHED["thread"].is_alive():
        return SCHED["thread"]

    stop = threading.Event()
    SCHED["stop"] = stop

    def loop():
        # 9b44f31c1854: wait on the stop event, but still tick on the cadence.
        while not stop.is_set():
            try:
                REGISTRY.tick()
                _report(True)
            except Exception as exc:  # noqa: BLE001 — the heartbeat never dies
                _report(False, "tick: %s" % exc)
            stop.wait(max(5, int(interval)))

    t = threading.Thread(target=loop, daemon=True, name="routines")
    SCHED["thread"] = t
    t.start()
    try:  # 9b44f31c1854: register the cooperative stopper with the shutdown owner.
        from longrun.core import shutdown as _shutdown
        _shutdown.register("routines.scheduler", stop_scheduler)
    except Exception:  # noqa: BLE001 — registration is best-effort
        pass
    return t


def stop_scheduler(timeout=5.0):
    """Cooperatively stop the heartbeat thread and join it within `timeout`.

    Returns True when the thread is gone (or was never started). Called by the
    service shutdown owner (`core/shutdown.run_all`).
    """
    stop = SCHED.get("stop")
    if stop is None:
        return True
    stop.set()
    t = SCHED.get("thread")
    if t and t.is_alive():
        t.join(timeout=max(0.1, float(timeout)))
        return not t.is_alive()
    return True


