"""Mid-run steering + abort inboxes (JAG-127b / JAG-129A).

A message the user types while a turn is still streaming (or a queued message the
app flushes) is queued here and injected as a user message at the next loop
boundary — the modern-IDE "steer" behaviour, with no second turn and no second SSE
stream. Abort is separate: steer redirects, abort stops; the loop checks the flag
on every iteration.

Extracted from ``server.py`` (JAG-375). Stdlib only.
"""
import threading
import time
import uuid

# JAG-127b: mid-run steering. A message the user types while a turn is still
# streaming (or a queued message the app flushes) is dropped here and injected
# as a user message at the next loop boundary — the modern-IDE "steer" behaviour,
# with no second turn and no second SSE stream.
STEER_INBOX = {}
_steer_lock = threading.Lock()


def push_steer(sess_id, text, steer_id=None):
    """Queue a steering message for a running session. Returns the new depth.

    JAG-796: the queue is the IN-MEMORY channel the loop drains; the same text is
    also recorded durably (`record_steer`) so the session transcript can show it
    even while the loop is still blocked and cannot drain it yet. A caller that
    needs the id up front (the HTTP endpoint echoes it) passes `steer_id`, so the
    steer is still recorded exactly ONCE.
    """
    text = str(text or "").strip()
    if not sess_id or not text:
        return 0
    record_steer(sess_id, text, steer_id=steer_id)
    with _steer_lock:
        q = STEER_INBOX.setdefault(sess_id, [])
        q.append(text)
        return len(q)


def drain_steer(sess_id):
    """Pop all steering messages for a session (called per loop iteration)."""
    with _steer_lock:
        # JAG-302: pop the key instead of re-inserting an empty list — the old
        # `STEER_INBOX[sess_id] = []` left a permanent empty entry for every
        # session that ever ran a turn (an unbounded dict).
        return STEER_INBOX.pop(sess_id, [])


def has_steer(sess_id):
    """JAG-129A: True when there is at least one steering message queued."""
    with _steer_lock:
        return bool(STEER_INBOX.get(sess_id))


def pending_count(sess_id):
    """How many steering messages are queued but NOT yet drained (peek).

    2026-12-09 (operator: *"cannot the architect … determine the RUN IDLE status
    of each session?"*): `sessions list` and `harness.status` reported `running`
    but NOT "this session is idle yet HOLDS undelivered instructions" — the exact
    stuck state in which a job-completion notice / steer sat in the inbox while no
    turn drained it. This read-only count lets ANY agent (architect, Telegram, a
    coordinator) see the difference between a cleanly idle session (0) and one that
    is idle with a backlog (N > 0) that still needs a turn.
    """
    with _steer_lock:
        return len(STEER_INBOX.get(sess_id) or [])


def take_stranded(sess_id):
    """Pop the UNCONSUMED steers for `sess_id`; return their texts (list[str]).

    2026-12-09 (session `architect`): a steer is drained ONLY at a loop boundary
    (`agent.drain_steer`). When the turn was blocked inside a long tool and then
    ended (Stop / interrupt) BEFORE that boundary, the queued steer is stranded:
    the durable log shows it in the transcript, but nothing ever feeds it to the
    model and no turn is running to drain it. The caller (the turn-end supervisor)
    pops the inbox here, re-delivers the texts as a real turn, and only THEN calls
    `drop_log_texts` — so a failed re-delivery can re-queue instead of losing the
    operator's words.
    """
    with _steer_lock:
        return STEER_INBOX.pop(sess_id, [])


def drop_log_texts(sess_id, texts):
    """Drop re-delivered steer texts from the durable log (one entry per text).

    After `take_stranded` + a successful re-delivery, the same words are already
    a REAL user message of the new turn; leaving them in `STEER_LOG` would make
    `stores.adopt_live_steers` fold a SECOND copy into the transcript on the next
    save. One text == one entry, so two identical steers still keep two records
    unless both are dropped here.
    """
    want = [str(t) for t in (texts or [])]
    if not want:
        return
    with _steer_log_lock:
        recs = STEER_LOG.get(sess_id) or []
        drop = list(want)
        kept = []
        for r in recs:
            t = str(r.get("text") or "")
            if t in drop:
                drop.remove(t)
                continue
            kept.append(r)
        if kept:
            STEER_LOG[sess_id] = kept
        else:
            STEER_LOG.pop(sess_id, None)


# JAG-796: the DURABLE side of a steer. STEER_INBOX above dies with the process
# and is only drained at a loop boundary, so a steer typed while the turn was
# blocked inside a dispatch (up to an hour) had NO trace anywhere: the operator's
# own message vanished from the chat and could not survive a reload. Every
# accepted steer is therefore ALSO recorded here, and `save_session` folds the
# missing ones into the transcript as REAL user messages (see
# `stores.adopt_live_steers`). Same shape as `_LIVE` (live operator fields): the
# record is kept for the life of the process and RE-APPLIED on every write, so a
# stale in-memory copy of the session cannot silently drop it either. Each record
# carries its own id, so two identical steers stay two messages.
STEER_LOG = {}              # sid -> [{"id": str, "text": str, "ts": float}]
_steer_log_lock = threading.Lock()


def record_steer(sess_id, text, steer_id=None):
    """Record a steer for the durable transcript fold. Returns its id."""
    text = str(text or "").strip()
    if not sess_id or not text:
        return ""
    sid_key = steer_id or uuid.uuid4().hex[:12]
    with _steer_log_lock:
        STEER_LOG.setdefault(sess_id, []).append(
            {"id": sid_key, "text": text, "ts": round(time.time(), 3)})
    return sid_key


def new_steer_id():
    """An id for a steer the caller needs to name BEFORE queueing it."""
    return uuid.uuid4().hex[:12]


def live_steers(sess_id):
    """Every steer recorded for this session (re-applied on each write)."""
    with _steer_log_lock:
        return [dict(it) for it in (STEER_LOG.get(sess_id) or [])]


def forget_steers(sess_id):
    """Drop BOTH steer stores for a session: the in-memory inbox and the log.

    JAG-302: the inbox is a per-session map that otherwise never shrinks; the
    durable log (JAG-796) would leak alongside it. Owning both here means the
    delete path holds no steering lock of its own — it just calls this.
    """
    with _steer_lock:
        STEER_INBOX.pop(sess_id, None)
    with _steer_log_lock:
        STEER_LOG.pop(sess_id, None)


# JAG-129A: abort of an in-flight chat turn (distinct from steer: steer
# redirects, abort stops). The loop checks the flag on every iteration.
#
# 2026-12-12 (operator: *"why this stop? I didn't stop it"*): a set of ids cannot
# say WHO asked, so the turn blamed the human for every abort — a dropped socket,
# a session delete, a Telegram /stop and a delegated stop all rendered
# "Interrupted by the user". The cause travels WITH the flag now.
ABORT_INBOX = set()
ABORT_REASON = {}
_abort_lock = threading.Lock()


def push_abort(sess_id, reason=""):
    """Flag `sess_id`'s turn for abort, remembering WHY (empty = unknown)."""
    if not sess_id:
        return False
    with _abort_lock:
        ABORT_INBOX.add(sess_id)
        if reason:
            ABORT_REASON[sess_id] = str(reason)
    return True


def is_aborted(sess_id):
    """True when `sess_id` has a live Stop: the loop's per-iteration abort guard.

    The public predicate on the abort inbox — cross-module callers (the agent
    loop, the HTTP handlers) read it here rather than touching `ABORT_INBOX`.
    """
    with _abort_lock:
        return sess_id in ABORT_INBOX


def abort_reason(sess_id):
    """WHY this session's turn was aborted (`""` when nobody said).

    The label a turn ends with must name the real cause: only `stop`/`stop_all`
    may blame the operator.
    """
    with _abort_lock:
        return ABORT_REASON.get(sess_id) or ""


def clear_abort(sess_id):
    """Drop the flag AND its cause: a stale reason would accuse the next turn."""
    with _abort_lock:
        ABORT_INBOX.discard(sess_id)
        ABORT_REASON.pop(sess_id, None)

