"""Mid-run steering + abort inboxes — a compat shim over the typed SessionInbox.

History (JAG-127b / JAG-129A / JAG-796): a message typed while a turn streams is
queued and injected as a user message at the next loop boundary; abort stops the
turn. That queue and its durable twin used to be TWO in-memory dicts with no
kind, no sender and no ack state — the queue died with the process, so a steer
typed while a turn was blocked had no queue trace and was lost on restart.

The ONE home for those records is now ``util.session_inbox`` (typed events, one
durable file per session). This module keeps the ORIGINAL function surface so the
~50 ``is_aborted`` call sites and every door keep working unchanged during the
migration; each function now delegates to ``session_inbox``. A steer is the
``steer_add`` kind.

The abort flag stays an in-process, SESSION-keyed flag here in W0; turn/run
scoping and the typed ``stop`` event land in W1/W2 (the ``stop`` kind exists in
the store schema). Stdlib only.
"""
import json
import os
import threading
import time
import uuid

from longrun.util import fswrite
from longrun.util import session_inbox as _ib
from longrun.util.paths import DATA_DIR


def push_steer(sess_id, text, steer_id=None, kind="steer_add", sender=None):
    """Queue a steering message for a running session. Returns the new depth.

    JAG-796: one typed event is BOTH the queue entry the loop drains and the
    durable record the transcript fold shows. A caller that needs the id up front
    (the HTTP endpoint echoes it) passes ``steer_id``; the append is idempotent
    on it, so the steer is recorded exactly ONCE.

    ``sender`` (2026-12-27): the identity of whoever queued the steer — a dict
    ``{"type","id"}`` for a delivery from another session, None for the
    operator's own. It rides the event so the loop and the transcript fold can
    attribute the message instead of rendering it as "YOU".

    W2: ``kind`` is the typed verb — ``steer_add`` (append a directive, the
    default) or ``steer_redirect`` (REPLACE the running turn's current directive
    at the next step). Both are drained by ``drain_steer``/``take_stranded``;
    the loop renders them differently (see ``agent._drain_inbound``). An unknown
    kind falls back to ``steer_add`` so a bad parameter can never wedge a turn.
    """
    text = str(text or "").strip()
    if not sess_id or not text:
        return 0
    if kind not in _ib.STEER_KINDS:
        kind = "steer_add"
    # 2026-01-01 (operator: a message he did not type must never read as his own):
    # the WebUI now FAILS CLOSED on an absent sender, so a steer with NO sender
    # is the operator's own door and is PROVEN as his with the shared token.
    # ONE default home: every caller that queues an operator steer inherits it.
    if sender is None:
        try:
            from longrun.util import provenance as _prov
            sender = _prov.OPERATOR_SRC
        except Exception:  # noqa: BLE001 — an unreadable codec keeps the old shape
            pass
    _ib.append(sess_id, kind, text=text, event_id=steer_id, sender=sender)
    return pending_count(sess_id)


def drain_steer(sess_id):
    """Pop all pending steering messages for a session (per loop iteration)."""
    return [str(e.get("text") or "")
            for e in _ib.drain(sess_id, kinds=_ib.STEER_KINDS)]


def has_steer(sess_id):
    """JAG-129A: True when there is at least one steering message queued."""
    return pending_count(sess_id) > 0


def pending_count(sess_id):
    """How many steering messages are queued but NOT yet drained (peek).

    2026-12-09 (operator: *"cannot the architect … determine the RUN IDLE status
    of each session?"*): ``sessions list`` and ``harness.status`` reported
    ``running`` but NOT "this session is idle yet HOLDS undelivered instructions".
    This read-only count lets ANY agent see a cleanly idle session (0) versus one
    that is idle WITH a backlog (N > 0) that still needs a turn.
    """
    return len(_ib.pending(sess_id, kinds=_ib.STEER_KINDS))


def take_stranded(sess_id):
    """Pop the UNCONSUMED steers for ``sess_id``; return their texts (list[str]).

    2026-12-09 (session ``architect``): a steer is drained only at a loop
    boundary. When the turn ended (Stop / interrupt) BEFORE that boundary the
    queued steer is stranded. The caller pops the inbox here, re-delivers the
    texts as a real turn, and only THEN calls ``drop_log_texts`` — so a failed
    re-delivery can re-queue instead of losing the operator's words.
    """
    return [str(e.get("text") or "")
            for e in _ib.drain(sess_id, kinds=_ib.STEER_KINDS)]


def take_stranded_events(sess_id):
    """Pop the UNCONSUMED steers as FULL events (text + sender).

    2026-01-01: `take_stranded` returns bare texts, so the re-delivered turn had
    no way to name who queued the steer it was carrying. The event carries the
    sender; the turn-end supervisor stamps it back into the content and meta.
    """
    return [e for e in _ib.drain(sess_id, kinds=_ib.STEER_KINDS)
            if str(e.get("text") or "").strip()]


def drop_log_texts(sess_id, texts):
    """Consume re-delivered steer texts so the fold cannot duplicate them.

    After ``take_stranded`` + a successful re-delivery, the same words are already
    a REAL user message of the new turn; leaving them live would make
    ``stores.adopt_live_steers`` fold a SECOND copy into the transcript. One text
    == one entry, so two identical steers still keep two records unless both are
    dropped here.
    """
    want = [str(t) for t in (texts or [])]
    if not want:
        return
    ids, evs = [], _ib.events(sess_id)
    for t in want:
        for e in evs:
            if (e.get("kind") in _ib.STEER_KINDS
                    and e.get("state") != "consumed"
                    and str(e.get("text") or "") == t
                    and e.get("id") not in ids):
                ids.append(e.get("id"))
                break
    if ids:
        _ib.ack(sess_id, ids, "consumed")


def record_steer(sess_id, text, steer_id=None):
    """Record a steer for the durable transcript fold ONLY (never queued). Returns its id.

    Distinct from ``push_steer``: this is the fold source — an already-applied
    directive that must appear in the transcript — so its event is stored
    ``applied`` and is never handed to the loop as pending work.
    """
    text = str(text or "").strip()
    if not sess_id or not text:
        return ""
    sid_key = steer_id or uuid.uuid4().hex[:12]
    ev = _ib.append(sess_id, "steer_add", text=text, event_id=sid_key, state="applied")
    return str((ev or {}).get("id") or sid_key)


def new_steer_id():
    """An id for a steer the caller needs to name BEFORE queueing it."""
    return uuid.uuid4().hex[:12]


def live_steers(sess_id):
    """Every steer recorded for this session and not yet consumed (the fold source)."""
    out = []
    for e in _ib.events(sess_id):
        if e.get("kind") in _ib.STEER_KINDS and e.get("state") != "consumed":
            out.append({"id": e.get("id"), "text": e.get("text"),
                        "ts": e.get("ts"), "sender": e.get("sender")})
    return out


def forget_steers(sess_id):
    """Drop this session's steering records (the delete cascade)."""
    _ib.forget(sess_id)


# JAG-129A: abort of an in-flight chat turn (distinct from steer: steer
# redirects, abort stops). The loop checks the flag on every iteration.
#
# 2026-12-12 (operator: *"why this stop? I didn't stop it"*): a set of ids cannot
# say WHO asked, so the turn blamed the human for every abort — a dropped socket,
# a session delete, a Telegram /stop and a delegated stop all rendered
# "Interrupted by the user". The cause travels WITH the flag now.
#
# W0 keeps this an in-process, session-keyed flag (semantics unchanged). W1 adds
# a TIMESTAMP so the turn-start clear can tell a STALE abort (a previous turn's
# Stop) from a FRESH one (the operator pressed Stop during THIS turn's planner
# window) — the race the old unconditional clear lost.
ABORT_INBOX = set()
ABORT_REASON = {}
ABORT_TS = {}
_abort_lock = threading.Lock()


def push_abort(sess_id, reason=""):
    """Flag ``sess_id``'s turn for abort, remembering WHY (empty = unknown)."""
    if not sess_id:
        return False
    with _abort_lock:
        ABORT_INBOX.add(sess_id)
        ABORT_TS[sess_id] = time.time()
        if reason:
            ABORT_REASON[sess_id] = str(reason)
    return True


def is_aborted(sess_id):
    """True when ``sess_id`` has a live Stop: the loop's per-iteration abort guard.

    2026-12-31: a DURABLE stop counts too (see `mark_stopped`). The in-process
    flag is wiped by a `systemctl restart`, so a session the operator stopped came
    back to life when boot continued its turn while a stop was recorded on disk.
    """
    with _abort_lock:
        if sess_id in ABORT_INBOX:
            return True
    return stopped(sess_id)


def abort_reason(sess_id):
    """WHY this session's turn was aborted (``""`` when nobody said)."""
    with _abort_lock:
        return ABORT_REASON.get(sess_id) or ""


def clear_abort(sess_id):
    """Drop the flag AND its cause: a stale reason would accuse the next turn."""
    with _abort_lock:
        ABORT_INBOX.discard(sess_id)
        ABORT_REASON.pop(sess_id, None)
        ABORT_TS.pop(sess_id, None)


def clear_stale_abort(sess_id, since):
    """Turn-start clear that KEEPS a Stop pressed DURING this turn (W1).

    JAG-431q cleared the abort unconditionally at turn start, so a Stop pressed
    while the turn was still in the planner window (the UI already shows it
    running) was silently wiped and the whole turn ran anyway. `since` is the
    moment THIS turn began: an abort stamped at or after it is the operator's
    live Stop and is KEPT; only an abort from BEFORE it (a previous turn) is
    cleared. Returns True when it cleared, False when it kept a fresh Stop.
    """
    with _abort_lock:
        ts = ABORT_TS.get(sess_id) or 0.0
        if ts and ts >= float(since):
            return False
        ABORT_INBOX.discard(sess_id)
        ABORT_REASON.pop(sess_id, None)
        ABORT_TS.pop(sess_id, None)
        return True


# --------------------------------------------------------------- durable stop --
# 2026-12-31 (operator, measured): a `sessions.stop` reported ok=True yet the
# target kept running. Two causes fixed here. (1) The abort flag above is PROCESS
# memory, so a `systemctl restart` between the stop and the next loop boundary
# erased it while boot (`core/inflight.recover`) continued the interrupted turn —
# a stopped session silently re-fired. (2) The stop was never READ BACK, so the
# caller narrated a stop that had not happened. A DURABLE marker fixes (1): it
# rides `is_aborted`, so the turn aborts at its next boundary even across a
# restart, and boot's resume skips it. It clears ONLY on an explicit, attributable
# reactivation (`reactivate`), so a stop is not a permanent brick.
STOPPED_FILE = os.path.join(DATA_DIR, "stopped_sessions.json")
_STOPPED_LOCK = threading.Lock()
_STOPPED_MEM = None


def _stopped_map():
    """`sid -> {ts, by, reason}` of the sessions stopped and not yet reactivated."""
    global _STOPPED_MEM
    if _STOPPED_MEM is None:
        try:
            with open(STOPPED_FILE, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            _STOPPED_MEM = data if isinstance(data, dict) else {}
        except Exception:  # noqa: BLE001 — a missing/corrupt file is "none stopped"
            _STOPPED_MEM = {}
    return _STOPPED_MEM


def _persist_stopped():
    try:
        fswrite.write_json(STOPPED_FILE, _stopped_map())
    except Exception:  # noqa: BLE001 — bookkeeping must never break a stop
        pass


def stopped(sid):
    """True when ``sid`` carries a durable operator stop (survives a restart)."""
    return str(sid or "").strip() in _stopped_map()


def stop_meta(sid):
    """The `{ts, by, reason}` of ``sid``'s durable stop, or None."""
    return _stopped_map().get(str(sid or "").strip())


def mark_stopped(sid, by="", reason=""):
    """Record a durable stop for ``sid`` AND flag its live turn (the ONE door).

    Writes `data/stopped_sessions.json` (so it outlives the process) and pushes
    the in-process abort — together they make `is_aborted` true now and after a
    restart. Idempotent.
    """
    sid = str(sid or "").strip()
    if not sid:
        return False
    with _STOPPED_LOCK:
        _stopped_map()[sid] = {"ts": round(time.time(), 3), "by": str(by or ""),
                               "reason": str(reason or "")}
        _persist_stopped()
    push_abort(sid, reason or "delegated stop")
    return True


def unmark_stopped(sid):
    """Clear ``sid``'s durable stop (an explicit reactivation owns this)."""
    sid = str(sid or "").strip()
    m = _stopped_map()
    if sid not in m:
        return False
    with _STOPPED_LOCK:
        m.pop(sid, None)
        _persist_stopped()
    return True


def reactivate(sid, by="operator"):
    """An EXPLICIT turn wakes a stopped session: clear the stop, say WHO woke it.

    The mandate (2026-12-31): "a stopped session STAYS stopped — any later
    reactivation is a visible, attributable event". Returns True when a stop was
    actually cleared (so a caller may publish its own notice); never raises.
    """
    sid = str(sid or "").strip()
    if not sid or not stopped(sid):
        return False
    meta = stop_meta(sid)
    unmark_stopped(sid)
    clear_abort(sid)
    try:
        from longrun.core import events as _events
        _events.publish("session.reactivated", session=sid, by=str(by or "operator"),
                        stopped_by=(meta or {}).get("by") or "")
    except Exception:  # noqa: BLE001 — the notice must never block the turn
        pass
    return True
