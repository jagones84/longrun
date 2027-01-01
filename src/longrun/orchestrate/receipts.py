"""The ONE delivery receipt of a subjob unit, and the durable subjob-state reads.

2027-01-01 (restart-proof dispatch). Measured live that day: 118 session→session
delegations, 90 exact duplicate deliveries, while the `job.subjob.duplicate` guard
fired ONCE — because it lived inside `orchestrate.jobs`' own retry loop and the
traffic went through the session→session doors (`sessions.send`, `agentcall.steer`),
which never consulted it. The receipt is therefore its OWN concern, out of the job
engine: `orchestrate.jobs` claims through it, every delivery door
(`util.delivery.send`) claims through it, and a parent reads its child's units
through it. ONE implementation, three readers — never a second truth.

A receipt whose owning process is GONE is stale and REAPED, so a restart's boot
re-arm is always a fresh delivery. A receipt whose owner is STILL ALIVE is honoured
whoever asks, so two live lanes can never run one unit.

Delivery decisions are read from DISK (this file's registry, the job store, the
turn checkpoint), never from process memory: the same answer must hold before and
after a `systemctl restart`.
"""
import os
import threading
import time

from longrun.util import paths
from longrun.util.fswrite import read_registry, write_json

DISPATCH_RECEIPT = paths.registry_file("LONGRUN_JOB_DISPATCH_FILE",
                                       "job_dispatch.json")
#: Bound on the receipt map so it cannot grow without limit.
DISPATCH_KEEP = 2000

_LOCK = threading.Lock()

# ---- the ONE subjob state machine (2027-01-01, one-entity-one-state) ----------
#
# A subjob is ONE entity that lives across the job engine, the session turn, the
# delivery doors and `delegate.status`. Its life is ONE durable state machine on
# its own row in the job store (`jobs.json` subjob record), NEVER derived from a
# private timer or a process-local copy:
#
#     delivered -> working <-> parked | waiting -> done | failed (terminal)
#
# A suspension (park / wait) is a STATE, never a closure. Every transition is
# written through `subjob_transition` (the ONE writer) and appended to the row's
# `transitions` history, so the next reader sees HOW the entity got here.
STATE_DELIVERED = "delivered"
STATE_WORKING = "working"
STATE_PARKED = "parked"
STATE_WAITING = "waiting"
STATE_DONE = "done"
STATE_FAILED = "failed"
STATE_TERMINAL = (STATE_DONE, STATE_FAILED)
STATE_OPEN = (STATE_DELIVERED, STATE_WORKING, STATE_PARKED, STATE_WAITING)

#: Legacy raw status values kept on the row (UI, existing pins) -> canonical state.
_RAW_TO_STATE = {
    "pending": STATE_DELIVERED, "delivered": STATE_DELIVERED,
    "running": STATE_WORKING, "working": STATE_WORKING, "retrying": STATE_WORKING,
    "parked": STATE_PARKED, "waiting": STATE_WAITING,
    "done": STATE_DONE, "failed": STATE_FAILED,
}
#: Canonical state -> the raw value stored on the durable row.
_STATE_TO_RAW = {
    STATE_DELIVERED: "pending", STATE_WORKING: "running",
    STATE_PARKED: "parked", STATE_WAITING: "waiting",
    STATE_DONE: "done", STATE_FAILED: "failed",
}
#: Bound on the per-subjob transition history.
TRANSITIONS_KEEP = 60


def _raw_subjob(jid, sub_id):
    """The durable subjob row for `(jid, sub_id)`, or ``{}`` (never raises)."""
    if not jid or not sub_id:
        return {}
    try:
        from longrun.orchestrate import jobs as _jobs
        job = _jobs.JOBS.get(jid) or {}
        row = (job.get("subjobs") or {}).get(sub_id) or {}
        return row if isinstance(row, dict) else {}
    except Exception:  # noqa: BLE001 — an unreadable store is "no row"
        return {}


def subjob_state(jid, sub_id):
    """The canonical state of `(jid, sub_id)` read from the durable row, or ``""``."""
    raw = str(_raw_subjob(jid, sub_id).get("status") or "")
    return _RAW_TO_STATE.get(raw, raw)


def subjob_snapshot(jid, sub_id):
    """A copy of the durable subjob row (state, result, error, ended, ...) or ``{}``."""
    return dict(_raw_subjob(jid, sub_id))


def apply_transition(row, state, event="", **fields):
    """Pure: apply ONE transition to a subjob row dict in place; return canonical state.

    The single transition rule (mandate 2027-01-01): used by `subjob_transition`
    (the durable writer) and by store-holders that already own a locked record
    (the boot reconcile mutates its loaded copy and saves once). One rule, no
    second implementation.
    """
    canonical = _RAW_TO_STATE.get(str(state or ""), str(state or ""))
    raw = _STATE_TO_RAW.get(canonical, str(state or ""))
    if not isinstance(row, dict) or not raw:
        return ""
    now = round(time.time(), 3)
    row["status"] = raw
    for k, v in (fields or {}).items():
        row[k] = v
    rec = {"ts": now, "state": canonical}
    if event:
        rec["event"] = str(event)
    hist = row.get("transitions")
    if not isinstance(hist, list):
        hist = []
    hist.append(rec)
    row["transitions"] = hist[-TRANSITIONS_KEEP:]
    if canonical in STATE_TERMINAL and not row.get("ended"):
        row["ended"] = now
    return canonical


def subjob_transition(jid, sub_id, state, event="", **fields):
    """Record ONE state transition on the subjob's durable row; return the new state.

    The ONE writer of a subjob's lifecycle (mandate 2027-01-01): the job engine,
    the delivery doors and the boot reconcile all call here, so every component
    reads the same transitions. `state` accepts the canonical name or the legacy
    raw value (`done`, `failed`, `running`, `parked`, ...); the raw value stays on
    the row for existing readers while the append-only `transitions` list keeps
    the history. Never raises; returns ``""`` when the row does not exist.
    """
    if not jid or not sub_id:
        return ""
    try:
        from longrun.orchestrate import jobs as _jobs
        out = {"state": ""}

        def _fn(j):
            s = (j.get("subjobs") or {}).get(sub_id)
            if not isinstance(s, dict):
                return
            out["state"] = apply_transition(s, state, event, **fields)
        _jobs.JOBS._update(jid, _fn)
        if out["state"]:
            try:
                from longrun.core.events import publish as _publish
                _publish("job.subjob.state", job=jid, subjob=sub_id,
                         state=out["state"], event=str(event or ""))
            except Exception:  # noqa: BLE001 — the event is observability, not control
                pass
        return out["state"]
    except Exception:  # noqa: BLE001 — a transition write must never break a turn
        return ""


def _pid_alive(pid):
    """True when process `pid` still exists (an unknown pid keeps its receipt)."""
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except Exception:  # noqa: BLE001 — permission/again: assume alive, never reap a live claim
        return True
    return True


def claim_delivery(jid, sub_id, attempt):
    """Claim the ONE delivery of ``(jid, sub_id, attempt)``; ``(owned, receipt)``.

    A receipt whose owning process is GONE is stale and REAPED, so a restart's boot
    re-arm is always a fresh delivery. A receipt whose owner is STILL ALIVE is
    respected whoever asks: the SAME live unit is never a second run (2027-01-01 —
    the check used to accept only ``pid == me``, so a second live process overwrote
    the claim and ran the unit twice). Never raises.
    """
    key = "%s/%s/%d" % (jid, sub_id or "-", int(attempt or 1))
    me = os.getpid()
    with _LOCK:
        d = read_registry(DISPATCH_RECEIPT)
        try:
            for k, v in list(d.items()):
                _owner = (v or {}).get("pid")
                if _owner != me and not _pid_alive(_owner):
                    d.pop(k, None)
        except Exception:  # noqa: BLE001 — a reap failure must not block a delivery
            pass
        rec = d.get(key)
        if isinstance(rec, dict) and _pid_alive(rec.get("pid")):
            # A LIVE owner (this process or another) holds the ONE delivery of this
            # unit: the caller gets a no-op receipt, never a second run.
            return False, dict(rec)
        rec = {"pid": me, "ts": round(time.time(), 3), "jid": str(jid),
               "subjob": sub_id, "attempt": int(attempt or 1)}
        d[key] = rec
        if len(d) > DISPATCH_KEEP:
            for k in sorted(d, key=lambda k: (d.get(k) or {}).get("ts") or 0)[:-DISPATCH_KEEP]:
                d.pop(k, None)
        try:
            write_json(DISPATCH_RECEIPT, d)
        except Exception:  # noqa: BLE001 — a receipt write must never break a dispatch
            pass
        return True, dict(rec)


def delivery_receipt(jid, sub_id, attempt=1):
    """The durable receipt for ``(jid, sub_id, attempt)``, or ``{}`` when unclaimed."""
    try:
        d = read_registry(DISPATCH_RECEIPT)
    except Exception:  # noqa: BLE001 — an unreadable registry is "no receipt"
        return {}
    rec = d.get("%s/%s/%d" % (jid, sub_id or "-", int(attempt or 1)))
    return dict(rec) if isinstance(rec, dict) else {}


def receipt_is_live(rec):
    """True when a receipt's owning process still exists (an unknown pid = alive)."""
    return bool(rec) and _pid_alive((rec or {}).get("pid"))


def subjob_is_open(jid, sub_id):
    """True while the subjob is in ANY non-terminal state — the idempotency gate.

    Read from the DURABLE job record, never process memory, so the answer is the
    same before and after a restart: `delivered`/`working` (incl. `retrying`),
    `parked` and `waiting` are open; a terminal `done`/`failed` is not. An
    unknown job or subjob is NOT open — there is nothing in flight to protect, so
    the delivery proceeds.
    """
    if not jid or not sub_id:
        return False
    try:
        from longrun.orchestrate import jobs as _jobs
        job = _jobs.JOBS.get(jid) or {}
    except Exception:  # noqa: BLE001 — an unreadable store is "not open"
        return False
    sub = (job.get("subjobs") or {}).get(sub_id) or {}
    return _RAW_TO_STATE.get(str(sub.get("status") or ""), "") in STATE_OPEN


def claim_delivery_once(jid, sub_id, attempt=1):
    """The ONE gate every door runs BEFORE delivering a subjob unit; ``(owned, receipt)``.

    ``owned=False`` means the unit was ALREADY delivered and is still non-terminal
    — the caller must deliver NOTHING and publish a `job.subjob.duplicate`. The
    receipt lives as long as the SUBJOB, not as long as the owning process/turn
    (mandate 2027-01-01): once a unit has a durable receipt, a redelivery of that
    unit is a no-op from ANY door while the subjob stays open — even after the
    claimant's pid died (a restart reaping a live claim used to re-deliver the
    same open subjob, exemplar J34.1 delivered 9 times in 32 minutes). A fresh
    unit of an OPEN subjob is still claimable through its own `attempt` (a real
    new attempt), and a terminal or unknown subjob is always claimable so work
    after a real ending is a NEW unit, never a false duplicate. Never raises.
    """
    if not sub_id:
        return True, {}
    if subjob_is_open(jid, sub_id):
        rec = delivery_receipt(jid, sub_id, attempt)
        if rec:
            # The durable receipt outlives its owner: the subjob is still open,
            # this unit was already delivered — no-op with the original receipt.
            return False, rec
        return claim_delivery(jid, sub_id, attempt)
    return True, delivery_receipt(jid, sub_id, attempt)


def release_delivery(jid, sub_id, attempt=1):
    """Drop a claim whose delivery FAILED, so the sender's retry is free again."""
    key = "%s/%s/%d" % (jid, sub_id or "-", int(attempt or 1))
    try:
        with _LOCK:
            d = read_registry(DISPATCH_RECEIPT)
            if isinstance(d.get(key), dict):
                d.pop(key, None)
                write_json(DISPATCH_RECEIPT, d)
    except Exception:  # noqa: BLE001 — releasing a claim must never raise
        pass


def turn_parked(sid):
    """True when the child's durable turn checkpoint says PARKED (a suspension)."""
    if not sid:
        return False
    try:
        from longrun.core import turnstate as _turnstate
        return str((_turnstate.load(sid) or {}).get("state") or "") == "parked"
    except Exception:  # noqa: BLE001 — no checkpoint is "not parked"
        return False


def _parked_reply(sid, subjob):
    """The resumed parked turn's reply, anchored on its own subjob message."""
    try:
        from longrun.orchestrate import jobs as _jobs
        from longrun.core import server as _srv
        msgs = (_srv.load_session(sid) or {}).get("messages") or []
        return _jobs.JOBS._best_reply(_jobs.JOBS._turn_tail(msgs, 0, "", subjob)) or ""
    except Exception:  # noqa: BLE001 — an unreadable session is "no reply"
        return ""


def boot_parked_subjobs(job, sessions):
    """Mark every PARKED subjob of a boot-reconcile job; return its parked agents.

    A parked child turn is a SUSPENSION, not a closure (mandate 2027-01-01): the row
    records `parked`, the receipt stays, no redelivery is made — boot's
    `inflight.recover` continues the same turn and `watch_parked_subjob` concludes
    it ONCE. Pure over the caller's loaded job record (the reconcile saves it).
    """
    parked = set()
    for sub in (job.get("subjobs") or {}).values():
        if not isinstance(sub, dict):
            continue
        aid = str(sub.get("agent") or "")
        st = str(sub.get("status") or "")
        sid = (sessions or {}).get(aid) or ""
        if st == "parked" or (
                st in ("running", "retrying", "delivered", "pending")
                and turn_parked(sid)):
            apply_transition(sub, "parked",
                             "boot: parked child continues (no redelivery)")
            parked.add(aid)
    return parked


def open_rows_kept(cur, subs):
    """The freshly minted rows safe to merge: an OPEN existing row IS the entity.

    A re-dispatch mints fresh `pending` rows for the same subjob ids. An existing
    row that is still in a non-terminal state (delivered/working/parked/waiting)
    keeps its durable state — replacing it with `pending` would erase a park and
    re-open a delivered unit (mandate 2027-01-01). A terminal row is replaced, so
    a genuine re-run of a finished job still runs.
    """
    out = {}
    for sub_id, row in (subs or {}).items():
        old = (cur or {}).get(sub_id)
        if isinstance(old, dict):
            st = _RAW_TO_STATE.get(str(old.get("status") or ""), "")
            if st in STATE_OPEN:
                continue
        out[sub_id] = row
    return out


def merge_plan_subjobs(job, subs):
    """Merge plan subjobs into a job row without clobbering an OPEN entity."""
    cur = job.setdefault("subjobs", {})
    cur.update(open_rows_kept(cur, subs))


def watch_parked_subjob(jid, aid, sid, sub_id):
    """Wait on a PARKED child's durable state and conclude its subjob ONCE.

    A park is a suspension of the ONE entity (mandate 2027-01-01): the child's
    parked turn is continued by boot (`inflight.recover`); this watcher only READS
    the durable state (subjob row + child turnstate) — never re-delivers, never
    retries on its own. When the child's turn ends the subjob is concluded through
    the SAME `subjob_transition` the live worker writes, so the conclusion happens
    once whichever lane gets there. Never raises.
    """
    if not sub_id:
        return
    try:
        from longrun.orchestrate import jobs as _jobs
        _JOBS = _jobs.JOBS
        while True:
            st = subjob_state(jid, sub_id)
            if not st or st in STATE_TERMINAL:
                return
            if _jobs.drain_requested():
                return                      # stopping: boot re-arms this watcher
            if not sid:
                subjob_transition(jid, sub_id, "failed", "parked child has no session")
                return
            if turn_parked(sid):
                time.sleep(0.25)
                continue
            try:
                from longrun.core import events as _ev
                if _ev.session_active(sid):
                    time.sleep(0.25)
                    continue
            except Exception:  # noqa: BLE001 — a liveness probe is best-effort
                pass
            out = _parked_reply(sid, sub_id)
            turn_status, reason = _jobs.parse_status(out)
            if turn_status is None:
                steps = _jobs.open_steps(sid)
                turn_status = "BLOCKED" if steps else "DONE"
                if steps:
                    reason = "%d open step(s): %s" % (len(steps), "; ".join(steps[:5]))
            if turn_status == "DONE":
                _JOBS._update(jid, lambda j: j.setdefault("runs", {}).__setitem__(
                    aid, {"state": "done", "result": out,
                          "ended": round(time.time(), 3)}))
                subjob_transition(jid, sub_id, "done",
                                  "parked turn resumed and finished", result=out)
            else:
                err = reason or "worker did not finish"
                _JOBS._update(jid, lambda j, _err=err: j.setdefault(
                    "runs", {}).__setitem__(
                    aid, {"state": "failed", "error": _err, "result": out,
                          "ended": round(time.time(), 3)}))
                subjob_transition(jid, sub_id, "failed",
                                  "parked turn resumed and failed", error=err, result=out)
                _JOBS._log_escalation(jid, aid, sid, sub_id, turn_status, err, retry=False)
            return
    except Exception:  # noqa: BLE001 — a watcher must never kill the job thread
        return


def subjob_units(aid):
    """Durable state of every subjob UNIT assigned to agent ``aid``.

    The parent's ONE read of what its child is doing (mandate pt 3): read from the
    job store, never process memory, so the answer is the same before and after a
    restart. ``status`` is the durable lifecycle (`pending`/`running`/`retrying`
    are in flight, `done`/`failed` terminal); ``on`` names the tool in flight when
    the worker's own turn checkpoint says so. Never raises.
    """
    out = []
    try:
        from longrun.orchestrate import jobs as _jobs
        for j in (_jobs.JOBS.list().get("jobs") or []):
            jid = str(j.get("id") or "")
            try:
                live = _jobs.JOBS._live_sessions(j) or {}
            except Exception:  # noqa: BLE001 — an unreadable map is "no session"
                live = {}
            for sub_id, sub in (j.get("subjobs") or {}).items():
                if not isinstance(sub, dict):
                    continue
                if str(sub.get("agent") or "") != str(aid or ""):
                    continue
                sid = str(live.get(str(sub.get("agent") or "")) or "")
                on = ""
                if sid and str(sub.get("status") or "") == "running":
                    try:
                        from longrun.core import turnstate as _ts
                        _pt = (_ts.load(sid) or {}).get("pending_tool") or {}
                        if isinstance(_pt, dict) and _pt.get("tool"):
                            on = "tool %s" % _pt.get("tool")
                    except Exception:  # noqa: BLE001 — no checkpoint is "on nothing"
                        on = ""
                _raw = str(sub.get("status") or "")
                out.append({"job": jid, "subjob": sub_id,
                            "status": _raw,
                            "state": _RAW_TO_STATE.get(_raw, _raw),
                            "attempt": sub.get("attempt"),
                            "session": sid, "since": sub.get("started"),
                            "ended": sub.get("ended"), "on": on})
    except Exception:  # noqa: BLE001 — a status read must never raise
        return []
    return out
