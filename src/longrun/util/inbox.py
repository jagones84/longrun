"""One delivery rule for a message that must reach a session (2026-11-08).

Three callers need the same answer to "how do I hand this text to a session that
may be busy": ``sessions.send`` (an agent messaging a peer), the job runner (a
finished job telling the agent that assigned it) and the dispatch path (a
teammate's completion notice). Keeping a copy of that branch in each of them is
two truths waiting to drift, so the rule lives here and they all call it:

  * BUSY (a turn is in flight) -> queue it with ``steering.push_steer``; the loop
    injects it as a user message at its next boundary, and the durable steer log
    keeps it visible in the transcript meanwhile.
  * IDLE -> start a real server-side turn (``orbit.dispatch_message``).

The race between the busy probe and the dispatch is closed by queueing when the
dispatch answers "busy": a lost wake-up is the defect this module exists to
prevent. Nothing here raises, and the result says which branch ran so the caller
can report it instead of guessing.
"""
import threading
import time


def report(mode, *, session="", job="", message_id=""):
    """The canonical delivery-contract line, shared by every delegation verb.

    `dispatch`, `graph.dispatch`, `sessions.send`, `sessions.goal` and `job.wait`
    all deliver through THIS module's rule (busy → steer, idle → turn), so they
    all report through this ONE formatter: mode + where + which job/message +
    how to monitor + how to wait. A new verb reuses it instead of inventing a
    fifth phrasing; a result that names a different monitor is a defect. Never
    raises: a reporting line must not break a delivery.
    """
    try:
        where = str(session or "").strip()
        head = "Delivery: %s" % (mode or "turn")
        if where:
            head += " → %s" % where
        if job:
            head += " · job %s" % job
        if message_id:
            head += " · msg %s" % message_id
        if (mode or "turn") == "turn":
            if message_id:
                tail = ("Monitor: `sessions.read`. "
                        "Wait: `sessions.wait` with message_id=%s." % message_id)
            else:
                tail = "Monitor: `sessions.read`."
        elif job:
            tail = ("Monitor: `job.get` {\"job\":\"%s\"} / `sessions.read`. "
                    "Wait: `job.wait` (bounded, one call; "
                    "never `sleep`/poll `job.get`)." % job)
        elif message_id:
            tail = ("Monitor: `sessions.read`. "
                    "Wait: `sessions.wait` with message_id=%s." % message_id)
        else:
            tail = "Monitor: `sessions.read`."
        return head + ". " + tail
    except Exception:  # noqa: BLE001 — reporting never breaks delivery
        return "Delivery: %s." % (mode or "turn")


def deliver(sess_id, text, from_session=None, kind=None, sender=None, payload=None):
    """Hand ``text`` to ``sess_id``: queue it if the session is busy, else start a turn.

    Returns ``{"ok", "mode": "steer"|"turn"|"", "session", "messages",
    "queue_depth"|"job", "error"}``. ``messages`` is the session's message count
    BEFORE the delivery, so a caller can read back exactly this reply.

    W3 ``kind``: a NON-steer typed event (today the job ``handoff``). Its record
    is the SessionInbox event, delivered exactly ONCE — BUSY appends a ``pending``
    event the loop drains and renders per kind (a ``handoff`` is an OBSERVATION,
    never a user bubble); IDLE starts a real turn AND leaves an ``applied`` record
    bound to the same text so the typed ledger shows the completion without the
    loop re-injecting it. ``kind=None``/``"user_msg"``/a steer kind keeps the
    original two-branch rule unchanged.
    """
    sid = str(sess_id or "").strip()
    body = str(text or "").strip()
    if not sid or not body:
        return {"ok": False, "mode": "", "session": sid, "messages": 0,
                "error": "session and message required"}
    if str(from_session or "").strip() == sid:
        return {"ok": False, "mode": "", "session": sid, "messages": 0,
                "error": "refusing to send a message to the calling session"}
    try:
        from longrun.core import server as srv
        sess = srv.load_session(sid)
    except Exception as e:  # noqa: BLE001 — a lookup failure must not crash a job
        return {"ok": False, "mode": "", "session": sid, "messages": 0,
                "error": "session lookup failed: %s" % e}
    if not sess:
        # BUG-016: same not-found envelope as the sessions tools (text kept for
        # the substring matchers in delivery.py / httpapi.py).
        return {"ok": False, "mode": "", "session": sid, "messages": 0,
                "code": "not_found", "subject": sid,
                "error": "no such session: %s" % sid}
    before = len(sess.get("messages") or [])
    # 2026-12-27 (operator: "not revendicating a message shall always be preceded
    # by who sent it"): a delivery that came from ANOTHER session must carry that
    # identity, so the target transcript (and its live SSE) says WHO sent it
    # instead of rendering it as the operator's own bubble ("YOU"). ONE
    # derivation here covers every caller — `delivery.send`, `sessions.goal`,
    # agentcall — because they all pass `from_session`.
    _fs = str(from_session or "").strip()
    _sender = sender
    if _sender is None and _fs:
        _sender = {"type": "session", "id": _fs}
    # 2027-01-01 (operator): a schedule-only resident (the Doc Keeper) takes
    # NO agent-originated turn through this door — checked BEFORE the
    # stopped-session reactivation below, so a refused send cannot even wake
    # it. Policy owner: `orchestrate.doc_keeper.refusal_for`.
    try:
        from longrun.orchestrate import doc_keeper as _dk
        _origin = ("routine" if (_sender or {}).get("type") == "routine"
                   else ("agent" if _fs else "operator"))
        _refusal = _dk.refusal_for(sid, _origin)
    except Exception:  # noqa: BLE001 — the guard must never break delivery
        _refusal = None
    if _refusal:
        return {"ok": False, "mode": "", "session": sid, "messages": before,
                "error": _refusal}
    # 2026-12-31: an explicit delivery REACTIVATES a stopped session — a stop is
    # not a permanent brick. Clear the durable marker and say WHO woke it, so a
    # stop followed by a delegation is a visible, attributable event, never a
    # silent resurrection. (Boot's own resume skips stopped sessions before it
    # ever reaches this door — see core/inflight.recover.)
    try:
        from longrun.util import steering as _steering
        if _steering.stopped(sid):
            _steering.reactivate(sid, by=(_fs or "operator"))
    except Exception:  # noqa: BLE001 — the wake-up must never block a delivery
        pass
    if _typed_event(kind):
        return _deliver_typed(sid, body, before, str(kind), _sender, payload)
    _is_busy = _busy(sid)
    _is_recent = _recent_turn(sid)
    if _is_busy or _is_recent:
        res = _queue(sid, body, before, _sender)
        if _is_recent and not _is_busy:
            # Queued ONLY by the recent-turn window: no loop may ever drain
            # this if that turn already ended — schedule the deferred wake.
            _schedule_deferred_wake(sid)
        return res
    # the declared identity (a label the caller passed) rides the idle turn too —
    # `_turn` takes the sender, not only the originating session, so a door that
    # says who it is is never silently re-attributed.
    _snd_arg = _fs or (_sender if isinstance(_sender, str) else "")
    res = _turn(sid, body, before, _fs, _snd_arg)
    if res.get("mode") == "busy":
        # Lost the race between the probe and the dispatch: queue instead of
        # dropping the message.
        return _queue(sid, body, before, _sender)
    if res.get("ok"):
        _mark_turn(sid)
    return res


def _typed_event(kind):
    """True for a non-steer, non-user typed event (today: a job ``handoff``)."""
    k = str(kind or "").strip()
    if not k or k == "user_msg":
        return False
    try:
        from longrun.util import session_inbox as _sib
        return k in _sib.KINDS and k not in _sib.STEER_KINDS
    except Exception:  # noqa: BLE001 — an unreadable store is not a typed event
        return False


def _admit_handoff(recipient, sender, payload):
    """Handoff admission (topology / hop budget / typed I/O / scoped forwarding).

    The ONE seam every typed ``handoff`` (a job completion, a routine result)
    crosses, so the policy in `orchestrate/handoff_policy` is enforced HERE
    rather than merely available: a declared rule can refuse the edge, demand a
    typed payload, or project the payload down to verified fields. The policy is
    DECLARED in config (`jobs.handoff`); the shipped default is permissive, so an
    undeclared deployment delivers exactly as before. Never raises — an unreadable
    policy ADMITS, because a guard bug must not drop a handoff.
    """
    try:
        from longrun.orchestrate import jobs as _jobs
        from longrun.orchestrate import handoff_policy as _hp
        stype, sid_ = "", ""
        if isinstance(sender, dict):
            stype = str(sender.get("type") or "")
            sid_ = str(sender.get("id") or "")
        elif sender:
            stype = str(sender)
        # Composite "type:id" so topology can gate per job/routine, not only
        # per sender type; allowed() also matches the bare type/id lanes.
        snd = "%s:%s" % (stype, sid_) if (stype and sid_) else (stype or sid_)
        # Hop-budget trail: prior handoff events in this recipient's inbox
        # from the same sender (type matches, and id matches when known).
        trail = []
        try:
            from longrun.util import session_inbox as _sib
            for ev in _sib.events(recipient):
                if ev.get("kind") != "handoff":
                    continue
                es = ev.get("sender") or {}
                et = str(es.get("type") or "") if isinstance(es, dict) else str(es or "")
                ei = str(es.get("id") or "") if isinstance(es, dict) else ""
                # Strict identity: when either side is known, both type and
                # id must match exactly; unknown-sender events never count.
                if stype and et != stype:
                    continue
                if sid_ and ei != sid_:
                    continue
                if not et and not ei:
                    continue
                trail.append(ev)
        except Exception:  # noqa: BLE001 — an unreadable inbox means no trail
            trail = []
        return _hp.admit(sender=snd, recipient=recipient, trail=trail,
                         payload=payload if isinstance(payload, dict) else {},
                         policy=_jobs.handoff_policy_config())
    except Exception:  # noqa: BLE001 — a guard bug admits, never drops a handoff
        return {"ok": True, "payload": payload}


def _deliver_typed(sid, body, before, kind, sender, payload):
    """ONE typed SessionInbox event, delivered by the busy/idle rule (W3)."""
    from longrun.util import session_inbox as _sib
    if str(kind) == "handoff":
        adm = _admit_handoff(sid, sender, payload)
        if not adm.get("ok"):
            return {"ok": False, "mode": str(kind), "session": sid,
                    "messages": before,
                    "error": "handoff denied: %s" % (adm.get("reason") or "policy")}
        payload = adm.get("payload", payload)
        # Scoped forwarding governs the delivered text too — but ONLY when a
        # field projection was actually declared (checks.scoped present) and
        # kept payload["text"]: an undeclared policy must never let a payload
        # key spoof the body. Otherwise the original body stands.
        if (isinstance(payload, dict) and payload.get("text")
                and "scoped" in (adm.get("checks") or {})):
            body = str(payload["text"])
    if _busy(sid) or _recent_turn(sid):
        _sib.append(sid, kind, text=body, sender=sender, payload=payload)
        return {"ok": True, "mode": kind, "session": sid, "messages": before,
                "queue_depth": _sib.depth(sid).get("pending")}
    res = _turn(sid, body, before)
    if res.get("mode") == "busy":
        _sib.append(sid, kind, text=body, sender=sender, payload=payload)
        return {"ok": True, "mode": kind, "session": sid, "messages": before,
                "queue_depth": _sib.depth(sid).get("pending")}
    if res.get("ok"):
        _mark_turn(sid)
        # Record-only: the turn already carries the words; an APPLIED event is
        # never drained again, so the loop cannot double-inject it.
        _sib.append(sid, kind, text=body, sender=sender, payload=payload,
                    state="applied")
    return res


# 2026-12-09 (operator: "la webui flickera, si aggiorna"): N job notices that
# arrive TOGETHER used to cost N turns — one `deliver` per finished job, each
# starting its own turn in the assigner's session, so three jobs finishing in the
# same second repainted the chat three times. A notice is not an operator
# instruction that must be answered the instant it lands: it is a status report,
# and the ONE turn it starts drains every notice queued behind it. So a delivery
# that finds a turn ALREADY in flight (or one started a moment ago, before
# `turn_active` has registered it) is QUEUED with `steering.push_steer` instead of
# starting a second turn; the loop injects the queued text at its next boundary.
# The marker closes the race the busy probe cannot: `_turn` returns before the
# turn's worker thread has called `turn_begin`, so a second notice arriving in
# that window would otherwise start a second turn.
_RECENT_TURN: dict = {}   # sid -> monotonic timestamp of the last started turn
_RECENT_TURN_WINDOW = 3.0  # seconds; long enough to cover the dispatch hand-off
_RECENT_TURN_LOCK = threading.Lock()


def _mark_turn(sid):
    with _RECENT_TURN_LOCK:
        _RECENT_TURN[sid] = time.monotonic()


def _recent_turn(sid):
    with _RECENT_TURN_LOCK:
        at = _RECENT_TURN.get(sid)
    return bool(at) and (time.monotonic() - at) < _RECENT_TURN_WINDOW


def _busy(sid):
    """True when a turn is running on `sid` — the owner is `core.events`."""
    try:
        from longrun.core import events
        return bool(events.turn_active(sid))
    except Exception:  # noqa: BLE001 — an unknown session is idle
        return False


def _queue(sid, body, before, sender=None):
    from longrun.util import steering
    depth = steering.push_steer(sid, body, sender=sender)
    return {"ok": True, "mode": "steer", "session": sid, "messages": before,
            "queue_depth": depth}


_WAKE_KINDS = ("user_msg", "steer_add", "steer_redirect")
_WAKE_LOCK = threading.Lock()
_WAKE_SCHEDULED: set[str] = set()


def _wake_parts(drained):
    """Split drained events into (render_parts, senders, raw_texts).

    2026-01-01: `wake_pending` joins every stranded event into ONE turn body. It
    used to join ONLY the texts, so an event queued by another session lost the
    sender it carried and the wake read as the operator's own words. Each part
    now names its sender in the CONTENT (`util.provenance.stamp_sender`, the ONE
    derivation); the operator's own events stay untagged.
    """
    parts, senders, texts = [], [], []
    for e in drained or []:
        txt = str(e.get("text") or "")
        if not txt.strip():
            continue
        snd = e.get("sender")
        texts.append(txt)
        if snd:
            senders.append(snd)
        try:
            from longrun.util import provenance as _prov
            parts.append(_prov.stamp_sender(txt, snd))
        except Exception:  # noqa: BLE001 — an unstamped body still carries the words
            parts.append(txt)
    return parts, senders, texts


def _wake_sender(senders):
    """The row-level identity of a wake turn: the first FOREIGN sender.

    2026-01-01 (operator order follow-up): the chat door now FAILS CLOSED on an
    undeclared caller, so a join with no foreign sender must SAY it is the
    operator's own (the steer store only receives `push_steer`'s operator default
    or a foreign sender that carries its own id) instead of leaving the door to
    guess.
    """
    try:
        from longrun.util import provenance as _prov
    except Exception:  # noqa: BLE001
        return ""
    for s in senders or []:
        if not _prov.is_operator(s):
            return _prov.sender_id(s) or _prov.sender_name(s)
    return _prov.OPERATOR_SRC


def wake_pending(sid, kinds=None):
    """Start ONE turn for pending user/steer events stranded by a finished turn.

    The loop drains the inbox only at step boundaries inside a running turn;
    a message queued after the last boundary (or queued by the recent-turn
    window when no turn was active) would strand forever. This is the ONE
    owner of the wake: idle + pending user/steer kinds -> drain them and
    start one turn with the joined texts via _turn (the /goal payload rule
    rides _turn). handoff alone never wakes; busy is a no-op. Never raises.
    Returns {"ok", "mode", "count", "session"}.
    """
    sid = str(sid or "").strip()
    if not sid:
        return {"ok": False, "mode": "", "count": 0, "session": sid,
                "error": "session required"}
    try:
        if _busy(sid):
            return {"ok": True, "mode": "busy", "count": 0, "session": sid}
        from longrun.util import session_inbox as _sib
        _kinds = tuple(kinds) if kinds else _WAKE_KINDS
        pend = _sib.pending(sid, kinds=_kinds)
        if not pend:
            return {"ok": True, "mode": "idle", "count": 0, "session": sid}
        # Re-check busy right before draining: a turn may have started
        # between the probe and here; its loop will drain at its boundary.
        if _busy(sid):
            return {"ok": True, "mode": "busy", "count": 0, "session": sid}
        drained = _sib.drain(sid, kinds=_kinds)
        # 2026-01-01 (operator: a message he did not type must never read as his
        # own): the wake joins the drained texts into ONE turn, so each event's
        # SENDER must survive the join. `_body` names it in the content; the
        # first foreign sender rides the turn as the row's meta identity.
        _parts, _senders, _texts = _wake_parts(drained)
        texts = _texts
        if not texts:
            return {"ok": True, "mode": "idle", "count": 0, "session": sid}
        body = "\n\n".join(_parts)
        res = _turn(sid, body, 0, _wake_sender(_senders))
        if res.get("mode") == "busy":
            # Lost the race: re-queue loss-safely instead of dropping words.
            # The sender rides back with each word: a re-queued steer that lost
            # its identity would surface as the operator's own message.
            from longrun.util import steering as _st
            for _e in (drained or []):
                _t = str(_e.get("text") or "")
                if _t.strip():
                    _st.push_steer(sid, _t, sender=_e.get("sender"))
            return {"ok": True, "mode": "busy", "count": 0, "session": sid}
        if not res.get("ok"):
            from longrun.util import steering as _st
            for _e in (drained or []):
                _t = str(_e.get("text") or "")
                if _t.strip():
                    _st.push_steer(sid, _t, sender=_e.get("sender"))
            return {"ok": False, "mode": "", "count": 0, "session": sid,
                    "error": str(res.get("error") or "wake turn could not start")}
        _mark_turn(sid)
        return {"ok": True, "mode": "turn", "count": len(texts), "session": sid,
                "job": str(res.get("job") or "")}
    except Exception as e:  # noqa: BLE001 — a wake must never break teardown
        return {"ok": False, "mode": "", "count": 0, "session": sid,
                "error": "wake_pending failed: %s" % e}


def _schedule_deferred_wake(sid):
    """One deferred wake check per session, after the recent-turn window.

    Deduped by sid: repeated queueing inside the window schedules at most
    one thread. The thread sleeps window+0.5s, then wake_pending re-checks
    busy+pending itself, so a turn that started meanwhile makes it a no-op.
    """
    sid = str(sid or "").strip()
    if not sid:
        return False
    with _WAKE_LOCK:
        if sid in _WAKE_SCHEDULED:
            return False
        _WAKE_SCHEDULED.add(sid)
    delay = float(_RECENT_TURN_WINDOW) + 0.5

    def _run():
        try:
            time.sleep(delay)
            wake_pending(sid)
        except Exception:  # noqa: BLE001 — a deferred wake must never raise
            pass
        finally:
            with _WAKE_LOCK:
                _WAKE_SCHEDULED.discard(sid)

    try:
        threading.Thread(target=_run, daemon=True).start()
        return True
    except Exception:  # noqa: BLE001
        with _WAKE_LOCK:
            _WAKE_SCHEDULED.discard(sid)
        return False


def _goal_payload(body):
    """True when this delivery is a `/goal ...` command (the ONE owner of the test).

    `sessions.goal` and `agentcall` deliver the objective as the text `/goal <x>`
    (tools.py), so the MODE is a fact of the PAYLOAD, not a flag the sender has
    to remember. Reading it here keeps every delivery door honest at once: a
    `/goal` message that started an ordinary chat turn was the 2026-12-12 defect
    (no `goal.*` event, no durable record, no independent verification).
    """
    try:
        from longrun.core.httpapi import GOAL_CMD
        return bool(GOAL_CMD.match(str(body or "")))
    except Exception:  # noqa: BLE001 — an unreadable module is not a goal
        return str(body or "").lstrip().lower().startswith("/goal")


def _turn(sid, body, before, sender_session="", sender=None):
    try:
        from longrun.orbit import api as orbit_api
        _mode = "goal" if _goal_payload(body) else "chat"
        # `sender` (label) + `sender_session` (origin chat) ride the turn so the
        # target transcript attributes the message instead of showing "YOU".
        # 2026-01-01 (operator order follow-up): the label is what the chat door
        # reads FIRST (`resolve_sender`), so an operator-owned delivery declares
        # `operator` here instead of leaving the door to fall to `internal`.
        res = orbit_api.dispatch_message(sid, body, mode=_mode,
                                         sender=(sender or sender_session or ""),
                                         sender_session=sender_session) or {}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "mode": "", "session": sid, "messages": before,
                "error": "turn could not start: %s" % e}
    job = (res.get("jobs") or [{}])[0]
    if str(job.get("state") or "") == "busy":
        return {"ok": False, "mode": "busy", "session": sid, "messages": before,
                "error": str(job.get("error") or "session %s is busy" % sid)}
    if not res.get("ok"):
        return {"ok": False, "mode": "", "session": sid, "messages": before,
                "error": str(res.get("error") or "turn could not start")}
    return {"ok": True, "mode": "turn", "session": sid, "messages": before,
            "job": str(job.get("job") or "")}
