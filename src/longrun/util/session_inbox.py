#!/usr/bin/env python3
"""SessionInbox — the durable, TYPED per-session event store (orchestrator protocol).

Every event a session must eventually ACT ON is a typed record here, instead of
untyped prose in an in-memory queue that dies with the process (the pre-W0
`steering` behaviour: a steer typed while a turn was blocked had no queue trace
and was lost on restart).

Kinds (the vocabulary the whole protocol speaks):

  * ``user_msg``        an ordinary message addressed to the session (may start a turn)
  * ``steer_add``       append a directive to the running turn (applied at a step boundary)
  * ``steer_redirect``  REPLACE the running turn's current directive (next step)
  * ``handoff``         a result/notice delivered BY a detached unit (job, routine,
                        subagent, agentcall peer) to the origin session; never a
                        user bubble, never starts a turn by itself
  * ``stop``            an explicit stop for a turn/run — the ONLY kind that may abort

Event shape::

    {"id", "kind", "sender": {"type","id"}, "session",
     "turn_id", "run_id", "job_id", "text", "payload",
     "ts", "state": "pending"|"applied"|"consumed", "idempotency_key"}

**Store location.** A JSON document per session in its OWN directory
(``LONGRUN_SESSION_INBOX_DIR``, default ``<data>/session_inbox``). It MUST NOT
live under ``data/sessions/``: ``stores.list_sessions()`` globs that dir for
``*.json`` and reads ``s["id"]``, so ONE foreign file there once killed
``/api/sessions`` (live 2026-10-22, see ``session_jobs.py`` header).

**Durability.** Written atomically (``util.fswrite``); pending events survive a
restart — the whole reason this store exists. Pure data + file IO: it publishes
nothing and starts no turn; the LOOP drains it at its boundaries.
"""
from __future__ import annotations

import os
import threading
import time
import uuid

from longrun.util.paths import DATA_DIR

KINDS = ("user_msg", "steer_add", "steer_redirect", "handoff", "stop")
STEER_KINDS = ("steer_add", "steer_redirect")
STATES = ("pending", "applied", "consumed")

STORE_DIR = os.environ.get("LONGRUN_SESSION_INBOX_DIR") or os.path.join(
    DATA_DIR, "session_inbox")

# Bounds: `limits.session_inbox_max_events` (config/tools.yaml, Settings ▸
# Harness) — read live on every trim, never a literal here. 0 = unbounded.
_LOCK = threading.RLock()


def __getattr__(name):
    # Back-compat: the old module constant MAX_EVENTS now resolves live
    # (PEP 562) instead of a stale import-time literal.
    if name == "MAX_EVENTS":
        return _max_events()
    raise AttributeError(name)


def _max_events():
    try:
        from longrun.model import context_limits as _cl
        return _cl.limit("session_inbox_max_events")
    except Exception:  # noqa: BLE001 — a broken config must never block append
        return 0


def _safe(ident):
    return "".join(c for c in str(ident or "") if c.isalnum() or c in "-_.")[:120]


def path_for(session):
    """The inbox ledger of one session (the delete cascade removes exactly this file)."""
    return os.path.join(STORE_DIR, _safe(session) + ".json")


def _empty(session):
    return {"session": str(session), "seq": 0, "events": []}


def _load(session):
    from longrun.util.fswrite import read_json
    doc = read_json(path_for(session), None)
    if not isinstance(doc, dict):
        return _empty(session)
    doc.setdefault("session", str(session))
    doc.setdefault("seq", 0)
    if not isinstance(doc.get("events"), list):
        doc["events"] = []
    return doc


def _save(session, doc):
    from longrun.util.fswrite import write_json
    os.makedirs(STORE_DIR, exist_ok=True)
    write_json(path_for(session), doc)


def _trim(doc):
    """Keep the ledger bounded: drop the OLDEST consumed events past the cap.

    Pending/applied events are never trimmed — a pending event is work the
    session still owes, and trimming it would silently drop the operator's words.
    """
    cap = _max_events()
    if cap <= 0 or len(doc["events"]) <= cap:
        return
    keep, over = [], len(doc["events"]) - cap
    for ev in doc["events"]:
        if over > 0 and ev.get("state") == "consumed":
            over -= 1
            continue
        keep.append(ev)
    doc["events"] = keep


def append(session, kind, *, text="", payload=None, sender=None, turn_id="",
           run_id="", job_id="", idempotency_key="", event_id=None, state="pending",
           ts=None):
    """Append one typed event. Returns the stored event.

    Idempotent on ``event_id`` (or ``idempotency_key``): appending the same id
    twice returns the FIRST event unchanged — the send path records an event and
    the queue both, and neither may double.

    ``state`` defaults to ``pending`` (work the loop still owes). A caller that is
    only RECORDING an already-applied event (the fold source) passes ``applied``,
    so it is never handed to the loop as queued work.

    Never raises on a bad kind or a missing session: it returns ``None`` (a
    delivery must not break the caller), exactly like the old ``push_steer``.
    """
    sid = str(session or "").strip()
    kind = str(kind or "").strip()
    if not sid or kind not in KINDS:
        return None
    if state not in STATES:
        state = "pending"
    key = str(idempotency_key or "").strip()
    with _LOCK:
        doc = _load(sid)
        want_id = str(event_id or "").strip() or key
        if want_id:
            for ev in doc["events"]:
                if str(ev.get("id") or "") == want_id:
                    return dict(ev)
        eid = want_id or uuid.uuid4().hex[:12]
        ev = {"id": eid, "kind": kind,
              "sender": dict(sender) if isinstance(sender, dict) else (sender or {}),
              "session": sid, "turn_id": str(turn_id or ""),
              "run_id": str(run_id or ""), "job_id": str(job_id or ""),
              "text": str(text or ""),
              "payload": payload if isinstance(payload, dict) else {},
              "ts": round(float(ts if ts is not None else time.time()), 3),
              "state": state,
              "idempotency_key": str(idempotency_key or "")}
        doc["events"].append(ev)
        doc["seq"] = int(doc.get("seq") or 0) + 1
        _trim(doc)
        _save(sid, doc)
        return dict(ev)


def events(session):
    """Every event for a session, oldest first (read-only)."""
    with _LOCK:
        return [dict(e) for e in _load(session)["events"]]


def pending(session, *, kind=None, kinds=None, limit=None):
    """Pending events, oldest first. Filter by one kind or a tuple of kinds."""
    want = set()
    if kind:
        want.add(str(kind))
    for k in (kinds or ()):
        want.add(str(k))
    with _LOCK:
        out = [dict(e) for e in _load(session)["events"]
               if e.get("state") == "pending" and (not want or e.get("kind") in want)]
    if limit:
        out = out[:int(limit)]
    return out


def drain(session, *, kinds=None, kind=None, limit=None, state="applied"):
    """Mark matching PENDING events ``state`` (default applied) and return them.

    This is the boundary drain: what the loop calls to take the work handed to
    it. Ordering is strict FIFO across the requested kinds.
    """
    if state not in ("applied", "consumed"):
        state = "applied"
    want = set()
    if kind:
        want.add(str(kind))
    for k in (kinds or ()):
        want.add(str(k))
    got = []
    with _LOCK:
        doc = _load(session)
        n = 0
        for ev in doc["events"]:
            if limit and n >= int(limit):
                break
            if ev.get("state") != "pending" or (want and ev.get("kind") not in want):
                continue
            ev["state"] = state
            n += 1
            got.append(dict(ev))
        if got:
            _save(str(session), doc)
    return got


def ack(session, ids, state="consumed"):
    """Move the named event ids to ``state`` (default consumed). Returns the count."""
    if state not in ("applied", "consumed"):
        state = "consumed"
    want = {str(i) for i in (ids or ())}
    if not want:
        return 0
    n = 0
    with _LOCK:
        doc = _load(session)
        for ev in doc["events"]:
            if str(ev.get("id") or "") in want and ev.get("state") != state:
                ev["state"] = state
                n += 1
        if n:
            _save(str(session), doc)
    return n


def depth(session):
    """Observability snapshot: counts per kind/state, oldest pending, last id."""
    with _LOCK:
        evs = _load(session)["events"]
    by_kind, states = {}, {"pending": 0, "applied": 0, "consumed": 0}
    oldest = None
    for e in evs:
        k = str(e.get("kind") or "?")
        by_kind[k] = by_kind.get(k, 0) + 1
        st = str(e.get("state") or "pending")
        states[st] = states.get(st, 0) + 1
        if st == "pending" and oldest is None:
            oldest = e.get("ts")
    return {"session": str(session), "total": len(evs), "pending": states["pending"],
            "applied": states["applied"], "consumed": states["consumed"],
            "by_kind": by_kind, "oldest_pending_ts": oldest,
            "last_id": (str(evs[-1].get("id") or "") if evs else "")}


def forget(session):
    """Delete the whole inbox of a session (the delete cascade). Returns True when a file was removed."""
    path = path_for(session)
    with _LOCK:
        try:
            os.remove(path)
            return True
        except OSError:
            return False
