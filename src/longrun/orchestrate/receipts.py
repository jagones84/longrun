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
    """True while the subjob is DELIVERED and not terminal — the idempotency gate.

    Read from the DURABLE job record, never process memory, so the answer is the
    same before and after a restart: `pending`/`running`/`retrying` are open, a
    terminal `done`/`failed` is not. An unknown job or subjob is NOT open — there is
    nothing in flight to protect, so the delivery proceeds.
    """
    if not jid or not sub_id:
        return False
    try:
        from longrun.orchestrate import jobs as _jobs
        job = _jobs.JOBS.get(jid) or {}
    except Exception:  # noqa: BLE001 — an unreadable store is "not open"
        return False
    sub = (job.get("subjobs") or {}).get(sub_id) or {}
    return str(sub.get("status") or "") in ("pending", "running", "retrying")


def claim_delivery_once(jid, sub_id, attempt=1):
    """The ONE gate every door runs BEFORE delivering a subjob unit; ``(owned, receipt)``.

    ``owned=False`` means the unit was ALREADY delivered and is still OPEN — the
    caller must deliver NOTHING and publish a `job.subjob.duplicate`. A terminal or
    unknown subjob is always claimable, so an attempt after a real ending is a NEW
    unit, never a false duplicate; that distinguishes "open" from "already handed
    over", which a bare status read cannot. Never raises.
    """
    if not sub_id:
        return True, {}
    if subjob_is_open(jid, sub_id):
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
                out.append({"job": jid, "subjob": sub_id,
                            "status": str(sub.get("status") or ""),
                            "attempt": sub.get("attempt"),
                            "session": sid, "since": sub.get("started"),
                            "ended": sub.get("ended"), "on": on})
    except Exception:  # noqa: BLE001 — a status read must never raise
        return []
    return out
