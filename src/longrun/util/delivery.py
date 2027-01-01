"""ONE delivery engine for every message handed to a session (2026-12-12).

Three callers, one engine: the operator's message-box (`/api/chat/steer`
+ chat send), `sessions.*` (`send`/`wait`/`stop`) and `agentcall.*`
(`steer`/`wait`/`stop`). The busy-vs-idle rule already lived in
`util.inbox.deliver`; what lived in THREE spellings was everything around
it — the send idempotency map, the `message_id` wait registry, the
`" [message from session …]"` envelope, the abort path. A copy in each
caller is three truths about "was it delivered, and how do I wait on it".

What lives here: `send` (idempotent hand-off + wait token), `wait_on`
(bounded wait on that token), `abort` (halt turn + background runs).
What does NOT: permission gates. Every caller runs its OWN gate first
(`_may_message` for a peer message, `_may_manage` for a halt, the
coordinator scope for a delegation steer, none for the operator's own
hand) and only then calls in. Returns are plain domain dicts — the
`exit_code`/`backend` envelope is each shell's own business.
"""
import json
import os
import threading
import time

from longrun.util import paths as _paths

_SENDS: dict[str, dict] = {}
_LOCK = threading.Lock()
_SENDS_KEEP = 256
_WATCHING: set[str] = set()

# `sessions.send` idempotency (I-3): a retried send (same sender, same target,
# same `idempotency_key`) returns the ORIGINAL message_id with
# `idempotent: true` instead of delivering the text a second time. Per sender,
# on disk so a restart does not resurrect the double delivery, bounded and
# TTL-pruned. Moved here verbatim from `tools.py` — one map, not two.
_IDEM_KEEP = 200
_IDEM_TTL = 24 * 3600.0


def _idem_path(sender):
    safe = "".join(c if c.isalnum() or c in "._-" else "_" for c in str(sender or ""))[:80]
    return os.path.join(_paths.MESSAGES_DIR, "idem", (safe or "unknown") + ".json")


def _idem_read(sender):
    try:
        with open(_idem_path(sender), "r", encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


# Public boundary (2026-12-12): ONE delivery engine is shared by the message-box,
# `sessions.*` and `agentcall.*`. Callers read these names, so no module has to
# reach a private attribute; the private aliases stay for the existing pins.
SENDS = _SENDS
LOCK = _LOCK
SENDS_KEEP = _SENDS_KEEP
IDEM_KEEP = _IDEM_KEEP
IDEM_TTL = _IDEM_TTL
idem_path = _idem_path
idem_read = _idem_read


def idem_lookup(sender, key, target):
    """The original message_id for (sender, key, target), or "" when none is live."""
    rec = _idem_read(sender).get(str(key or ""))
    if not isinstance(rec, dict):
        return ""
    try:
        age = time.time() - float(rec.get("ts") or 0)
    except (TypeError, ValueError):
        return ""
    if age > _IDEM_TTL or str(rec.get("session") or "") != str(target or ""):
        return ""
    return str(rec.get("message_id") or "")


def idem_store(sender, key, target, message_id):
    """Remember `key -> message_id` for this sender (TTL-pruned, bounded, atomic)."""
    now = time.time()
    live = {}
    for k, v in _idem_read(sender).items():
        try:
            if now - float(v.get("ts") or 0) <= _IDEM_TTL:
                live[k] = v
        except (AttributeError, TypeError, ValueError):
            continue
    live[str(key)] = {"message_id": message_id, "session": target, "ts": now}
    if len(live) > _IDEM_KEEP:
        for k in sorted(live, key=lambda x: float(live[x].get("ts") or 0))[:len(live) - _IDEM_KEEP]:
            live.pop(k, None)
    path = _idem_path(sender)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(live, f)
        os.replace(tmp, path)
    except OSError:
        pass


def _register(rec):
    message_id = rec["message_id"]
    with _LOCK:
        _SENDS[message_id] = rec
        if len(_SENDS) > _SENDS_KEEP:
            oldest = sorted(_SENDS, key=lambda mid: _SENDS[mid].get("created", 0))
            for old_id in oldest:
                if len(_SENDS) <= _SENDS_KEEP:
                    break
                if _SENDS[old_id].get("state") == "done":
                    _SENDS.pop(old_id, None)
            if len(_SENDS) > _SENDS_KEEP:
                oldest = sorted(_SENDS, key=lambda mid: _SENDS[mid].get("created", 0))
                for old_id in oldest:
                    if len(_SENDS) <= _SENDS_KEEP:
                        break
                    _SENDS.pop(old_id, None)
    _sends_write()
    return message_id


#: The wait registry on disk. `_SENDS` lived ONLY in the process, so after a
#: restart `sessions.wait` on an existing `message_id` answered "no pending session
#: message" and a turn parked on that wait could never be woken — measured
#: 2026-12-31 23:26, the `architect` parked on `sessions.wait` at 23:25:57, its peer
#: finished at 23:27:55, and nobody ever woke it: hung forever. The token now
#: survives the restart, so the resumed turn's wait resolves the peer's DURABLE
#: state (its orbit job / transcript) and returns at once when the peer is terminal.
_SENDS_PATH = os.path.join(_paths.MESSAGES_DIR, "sends.json")
#: A wait token older than this is not re-armed: it is a leftover, not a live wait.
_SENDS_TTL = 12 * 3600.0


def _sends_write():
    """Persist the wait registry (bounded, atomic, best effort — the `idem_store` pattern)."""
    now = time.time()
    try:
        with _LOCK:
            live = {mid: dict(rec) for mid, rec in _SENDS.items()
                    if now - float(rec.get("created") or 0) <= _SENDS_TTL}
        if len(live) > _SENDS_KEEP:
            oldest = sorted(live, key=lambda mid: live[mid].get("created", 0))
            for mid in oldest[:len(live) - _SENDS_KEEP]:
                live.pop(mid, None)
        os.makedirs(os.path.dirname(_SENDS_PATH), exist_ok=True)
        tmp = _SENDS_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(live, f)
        os.replace(tmp, _SENDS_PATH)
    except Exception:  # noqa: BLE001 — bookkeeping must never break a send
        pass


def _sends_load():
    """Merge the durable wait registry into memory (cheap; a no-op once loaded)."""
    try:
        with open(_SENDS_PATH, "r", encoding="utf-8") as f:
            disk = json.load(f)
    except (OSError, ValueError):
        return
    if not isinstance(disk, dict):
        return
    now = time.time()
    with _LOCK:
        for mid, rec in disk.items():
            if not isinstance(rec, dict) or mid in _SENDS:
                continue
            try:
                if now - float(rec.get("created") or 0) > _SENDS_TTL:
                    continue
            except (TypeError, ValueError):
                continue
            _SENDS[mid] = rec


def _remember(mid, rec):
    """Update one wait record in memory AND on disk (the restart-surviving registry)."""
    with _LOCK:
        _SENDS[mid] = rec
    _sends_write()


def resume():
    """Re-arm every LIVE wait after a restart (2027-01-01).

    The per-send watcher (`_watch_send`) is process memory too: after a restart
    nobody pushed the peer's completion to a sender that had stopped polling — the
    exact hole the watcher was written to close. One call at boot, same registry,
    same reader, no second implementation. Best effort, never raises.
    """
    try:
        _sends_load()
        with _LOCK:
            live = {mid: dict(rec) for mid, rec in _SENDS.items()}
        for mid, rec in live.items():
            if str(rec.get("state") or "") in ("done", "error"):
                continue
            if rec.get("handoff_delivered"):
                continue
            sender = str(rec.get("from_session") or "").strip()
            peer = str(rec.get("session") or "").strip()
            if not sender or sender == "unknown" or not peer or sender == peer:
                continue
            start_watcher(mid)          # the public knob: one arming policy, overridable
    except Exception:  # noqa: BLE001 — re-arming must never block startup
        pass


def _watch_send(message_id):
    """Awaiter watcher (2026-12-28): push completion to the sender, no polling.

    sessions.send used to be fire-and-forget: the sender only learned the
    peer finished by polling sessions.wait, so a sender that stopped polling
    never saw the result (Architect/A2, operator screenshot was delivery).
    One daemon thread per send reuses wait_on (the ONE completion reader)
    and delivers ONE typed handoff via inbox.deliver(kind="handoff") — the
    same path job completions use. Never raises.
    """
    try:
        while True:
            res = wait_on(message_id, timeout_secs=30)
            state = str(res.get("state") or "")
            if state == "running":
                with _LOCK:
                    if message_id not in _SENDS:
                        return
                continue
            break
        with _LOCK:
            rec = dict(_SENDS.get(message_id) or {})
            if rec.get("handoff_delivered"):
                return
            rec["handoff_delivered"] = True
            _SENDS[message_id] = rec
        # Durable BEFORE the delivery: the completion notice is delivered ONCE,
        # even across a restart (2027-01-01 — the flag used to live in memory only
        # and boot's `resume()` re-armed the watcher, re-notifying the same peer
        # completion five times in five hours). At-most-once beats a repeat.
        _remember(message_id, rec)
        sender = str(rec.get("from_session") or "").strip()
        peer = str(rec.get("session") or "").strip()
        if not sender or sender == "unknown" or not peer or sender == peer:
            return
        reply = str(res.get("reply") or "")[:4000]
        if state == "done":
            body = ("[sessions.send completion] peer session %s finished "
                    "(message_id=%s).\n%s" % (peer, message_id,
                    reply or "(peer completed without a final text reply)"))
        else:
            body = ("[sessions.send completion] peer session %s ended with "
                    "state=%s (message_id=%s): %s" % (peer, state or "unknown",
                    message_id, str(res.get("error") or "")[:500]))
        from longrun.util import inbox as inbox_mod
        inbox_mod.deliver(sender, body, kind="handoff",
                          sender={"type": "session", "id": peer},
                          payload={"message_id": message_id, "session": peer,
                                   "job": rec.get("job"), "state": state,
                                   "via": "sessions.send"})
    except Exception:  # noqa: BLE001 — a watcher must never break the peer turn
        pass
    finally:
        with _LOCK:
            _WATCHING.discard(message_id)


def _start_watcher(message_id):
    with _LOCK:
        if message_id in _WATCHING:
            return False
        _WATCHING.add(message_id)
    try:
        threading.Thread(target=_watch_send, args=(message_id,), daemon=True).start()
        return True
    except Exception:  # noqa: BLE001
        with _LOCK:
            _WATCHING.discard(message_id)
        return False


# 2027-01-01 (park mandate): the durable wait registry and its boot re-arm are read
# by the boot path (`httpapi` -> `resume`) and locked by the park pin, so they get
# the same public boundary as the names above — no caller reaches a private
# attribute (the module docstring says why). Here: all three exist by now.
sends_path = _SENDS_PATH
register = _register
start_watcher = _start_watcher
# `delegate.status` reads the wait registry to answer "waiting, on which peer" — the
# same public boundary, so no caller reaches a private attribute.
sends_load = _sends_load


def _send_for_subjob(job, subjob):
    """The live wait record for a subjob unit, or ``{}``.

    Consulted by the idempotency gate: a refused duplicate hands the sender the
    ORIGINAL `message_id`, so its retry becomes a wait on the conclusion instead of
    a second delivery — no blind timer retry. Reads the durable registry too, so the
    handle survives a restart.
    """
    _load_if_missing()
    with _LOCK:
        for rec in list(_SENDS.values()):
            if (str(rec.get("subjob") or "") == str(subjob or "")
                    and str(rec.get("job") or "") == str(job or "")):
                return dict(rec)
    return {}


def _load_if_missing():
    """Merge the durable wait registry in when the in-process map is empty."""
    with _LOCK:
        if _SENDS:
            return
    _sends_load()


def send(target, text, from_session=None, idempotency_key="", via="",
         job="", subjob="", attempt=1):
    """Hand `text` to `target`: steer a running turn, start one when idle.

    Never waits — the caller continues and reads the reply later with
    `wait_on(message_id)`. Idempotent on `(sender, key, target)`: a retry
    returns the original token and delivers nothing twice. The gate ran
    BEFORE this call, in the caller. `target`/`text` must already be
    validated (both non-empty); a breach is a caller bug, refused here.

    2027-01-01 (restart-proof dispatch): when the caller NAMES the unit it is
    handing over (`job` + `subjob`), the ONE delivery receipt of
    `orchestrate.jobs` is consulted BEFORE anything is delivered. A subjob that is
    already OPEN gets a no-op with a `job.subjob.duplicate` receipt — whoever asks
    (a dispatcher, a parent session resumed after a restart, a retry) — and
    NOTHING is delivered, so the turn already working on that subjob is never
    preempted. The sender gets the ORIGINAL `message_id` back and waits on it
    instead of re-sending.
    """
    target = str(target or "").strip()
    text = str(text or "").strip()
    if not target or not text:
        return {"ok": False, "error": "session and message required"}
    sender = from_session or "unknown"
    key = str(idempotency_key or "").strip()
    _subjob = str(subjob or "").strip()
    _jobid = str(job or "").strip()
    _claimed = False
    if _subjob:
        from longrun.orchestrate import receipts as _receipts
        _owned, _receipt = _receipts.claim_delivery_once(_jobid, _subjob, attempt)
        if not _owned:
            prior = _send_for_subjob(_jobid, _subjob)
            try:
                from longrun.core.events import publish as _publish
                _publish("job.subjob.duplicate", job=_jobid, subjob=_subjob,
                         attempt=int(attempt or 1), session=target,
                         receipt=_receipt)
            except Exception:  # noqa: BLE001 — a receipt is observability, not control
                pass
            _mid = str((prior or {}).get("message_id") or "")
            return {"ok": True, "session": target, "duplicate": True,
                    "idempotent": True, "job": _jobid or None, "subjob": _subjob,
                    "state": "open", "message_id": _mid,
                    "mode": (prior or {}).get("mode") or "turn",
                    "stdout": ("duplicate delivery of subjob %s%s — it is already "
                               "OPEN and in flight; nothing was delivered and the "
                               "running turn was NOT interrupted. %s"
                               % (_subjob, (" of job %s" % _jobid) if _jobid else "",
                                  ("Wait on message_id=%s for its conclusion."
                                   % _mid) if _mid else
                                  "Read the state with delegate.status / job.get."))}
        _claimed = True
    if key:
        seen = idem_lookup(sender, key, target)
        if seen:
            with _LOCK:
                prior = dict(_SENDS.get(seen) or {})
            if not prior:
                seen = None
        if seen:
            return {"ok": True, "session": target,
                    "mode": prior.get("mode") or "turn",
                    "job": prior.get("job"), "message_id": seen,
                    "idempotent": True,
                    "stdout": ("duplicate send: idempotency_key %r already went to %s "
                               "as %s; nothing was delivered again. Continue your "
                               "work; call sessions.wait with message_id=%s to read "
                               "the reply." % (key, target, seen, seen))}
    _via = str(via or "").strip()
    payload = ("[message from session %s%s]\n%s\n\n"
               "Reply to this message in your next assistant response. "
               "The sender can inspect this chat with sessions.read and wait "
               "for your turn with sessions.wait."
               % (from_session or "unknown",
                  (" via " + _via) if _via else "", text))
    from longrun.util import inbox as inbox_mod
    res = inbox_mod.deliver(target, payload, from_session=from_session)
    if not res.get("ok"):
        if _claimed:
            # The delivery did NOT happen: free the unit so the sender's retry is a
            # real delivery again, never a false duplicate.
            try:
                from longrun.orchestrate import receipts as _receipts
                _receipts.release_delivery(_jobid, _subjob, attempt)
            except Exception:  # noqa: BLE001 — a failed release must not mask the error
                pass
        err = str(res.get("error") or "delivery failed")
        if "no such session" in err:
            err += " (use action=list to find it, action=read to check the reply)"
        return {"ok": False, "error": err}
    message_id = "%s:%d:%s" % (target, time.time_ns(), os.urandom(4).hex())
    rec = {"message_id": message_id, "session": target,
           "from_session": from_session or "unknown",
           "via": str(via or "").strip(),
           "before_messages": int(res.get("messages") or 0),
           "state": "running", "created": time.time(),
           "mode": res.get("mode") or "turn"}
    if _subjob:
        # The unit this hand-off carries, so a later redelivery of the same OPEN
        # subjob resolves to THIS message_id (the sender waits instead of resending).
        rec["job"] = _jobid or None
        rec["subjob"] = _subjob
        rec["attempt"] = int(attempt or 1)
    if rec["mode"] == "turn":
        rec["job"] = rec.get("job") or res.get("job")
    else:
        rec["queue_depth"] = int(res.get("queue_depth") or 0)
    # The token is the completion signal (not the delivery decision), so it
    # is still read here — from the async peer's registry.
    from longrun.core import events as _events
    active_info = _events.active_info(target)
    if active_info:
        rec["active_token"] = active_info.get("tok")
        rec["observed_active"] = True
    _register(rec)
    # 2026-12-28: sessions.send registers the sender as awaiter — completion
    # is PUSHED as a typed handoff, so the sender never has to poll.
    _handoff = bool(str(via or "").strip() == "sessions.send"
                    and from_session and str(from_session) != "unknown"
                    and str(from_session) != target)
    if _handoff:
        _start_watcher(message_id)
    if key:
        # Recorded only AFTER a real delivery, so a failed dispatch leaves
        # the key free for the caller's retry.
        idem_store(sender, key, target, message_id)
    if rec["mode"] == "steer":
        return {"ok": True, "session": target, "mode": "steer",
                "message_id": message_id, "queue_depth": rec["queue_depth"],
                "handoff": _handoff,
                "stdout": ("delivered into the peer's RUNNING turn (queue depth %d). "
                           "Completion handoff: a typed handoff event will be delivered "
                           "to your session when the peer turn finishes — no polling "
                           "needed (sessions.wait still works). %s" % (rec["queue_depth"],
                                   inbox_mod.report("steer", session=target,
                                                    message_id=message_id)))}
    return {"ok": True, "session": target, "mode": "turn",
            "job": rec.get("job"), "message_id": message_id,
            "handoff": _handoff,
            "stdout": ("peer was idle: started a server-side turn (%s). "
                       "Completion handoff: a typed handoff event will be delivered "
                       "to your session when the peer turn finishes — no polling "
                       "needed (sessions.wait still works). %s" % (rec.get("job"),
                               inbox_mod.report("turn", session=target,
                                                job=rec.get("job") or "",
                                                message_id=message_id)))}


def _durable_job_status(rec):
    """The peer's completion read from DURABLE state (checkpoint + transcript).

    After a restart the Orbit job registry (process memory) is gone; what survives
    is the peer's turn checkpoint (`turnstate`) and its transcript. A PARKED turn
    is a SUSPENSION (still not finished — never a false completion notice), a live
    checkpoint is still running, and a closed/absent checkpoint with a new
    assistant reply is DONE. Returns None when nothing durable can decide (the
    caller keeps the legacy "unknown" answer). Never raises.
    """
    sid = str((rec or {}).get("session") or "")
    if not sid:
        return None
    ts = {}
    try:
        from longrun.core import turnstate as _turnstate
        ts = _turnstate.load(sid) or {}
    except Exception:  # noqa: BLE001 — no checkpoint is "no live turn"
        ts = {}
    st = str(ts.get("state") or "")
    if st == "parked":
        return {"state": "parked", "ended": None}
    if st == "running":
        return {"state": "running", "ended": None}
    try:
        from longrun.core import server as _server
        sess = _server.load_session(sid) or {}
    except Exception:  # noqa: BLE001 — an unreadable session is "cannot decide"
        return None
    msgs = sess.get("messages") or []
    try:
        before = int((rec or {}).get("before_messages") or 0)
    except (TypeError, ValueError):
        before = 0
    tail = msgs[before:]
    if any(isinstance(m, dict) and m.get("role") == "assistant" for m in tail):
        return {"state": "done", "ended": time.time()}
    if tail:
        return {"state": "running", "ended": None}
    return None


def wait_on(message_id, timeout_secs=180, caller_session=None):
    """Block bounded until the peer's turn for `message_id` ends.

    The sanctioned replacement for sleep/poll loops: store reads only, no
    model round-trips. On timeout reports the live state with
    `state: running` — never an error, so the caller waits again or moves
    on. Pure observation: never mutates the peer.
    """
    message_id = str(message_id or "").strip()
    if not message_id:
        return {"ok": False, "error": "message_id required"}
    with _LOCK:
        rec = dict(_SENDS.get(message_id) or {})
    if not rec:
        # 2027-01-01 (park mandate): the wait token OUTLIVES the process. A turn
        # parked on this wait is continued after a restart and re-reads its
        # message_id here; without the durable registry it got "no pending session
        # message" and the parked turn could never be woken.
        _sends_load()
        with _LOCK:
            rec = dict(_SENDS.get(message_id) or {})
    if not rec:
        return {"ok": False, "state": "unknown", "message_id": message_id,
                "error": "no pending session message: %s" % message_id}
    if rec.get("state") == "error":
        return {"ok": False, "state": "error",
                "message_id": message_id, "session": rec["session"],
                "job": rec.get("job"), "ended": rec.get("ended"),
                "error": rec.get("error") or "peer job failed"}
    if rec.get("state") == "done":
        reply = rec.get("reply") or ""
        return {"ok": True, "state": "done",
                "message_id": message_id, "session": rec["session"],
                "job": rec.get("job"), "ended": rec.get("ended"),
                "reply": reply,
                "stdout": ("peer completed; response follows:\n" + reply
                           if reply else "peer completed without a final text reply")}
    try:
        timeout = float(timeout_secs)
    except (TypeError, ValueError):
        timeout = 180.0
    timeout = max(0.0, min(timeout, 900.0))
    deadline = time.monotonic() + timeout
    _sub = str(rec.get("subjob") or "")
    _jobid = str(rec.get("job") or "")
    while True:
        # A subjob-tagged send waits on the SUBJOB's durable state machine (the
        # ONE home), never on the in-memory Orbit registry (a team job id is not
        # an Orbit job — that mismatch answered "peer job is no longer tracked"
        # forever after a restart).
        _sub_state = ""
        if _sub and _jobid:
            from longrun.orchestrate import receipts as _receipts
            _sub_state = _receipts.subjob_state(_jobid, _sub)
            if _sub_state in _receipts.STATE_TERMINAL:
                snap = _receipts.subjob_snapshot(_jobid, _sub)
                rec["ended"] = snap.get("ended") or time.time()
                rec["reply"] = str(snap.get("result") or "")
                if _sub_state == _receipts.STATE_DONE:
                    rec["state"] = "done"
                    _remember(message_id, rec)
                    return {"ok": True, "state": "done",
                            "message_id": message_id, "session": rec["session"],
                            "job": rec.get("job"), "subjob": _sub,
                            "subjob_state": _sub_state,
                            "ended": rec["ended"], "reply": rec["reply"],
                            "stdout": ("subjob %s is DONE; response follows:\n%s"
                                       % (_sub, rec["reply"] or "(no result text)"))}
                rec["state"] = "error"
                rec["error"] = str(snap.get("error") or "subjob failed")
                _remember(message_id, rec)
                return {"ok": False, "state": "error",
                        "message_id": message_id, "session": rec["session"],
                        "job": rec.get("job"), "subjob": _sub,
                        "subjob_state": _sub_state, "ended": rec["ended"],
                        "error": rec["error"]}
        job_info = None
        if not _sub_state and rec.get("mode") == "turn":
            from longrun.orbit import api as orbit_api
            job_info = orbit_api.job_status(rec.get("job"))
            if job_info is None:
                # The Orbit runner is process memory: after a restart it no longer
                # knows the job, but the peer's DURABLE state does (checkpoint +
                # transcript). Resolve from there instead of answering "unknown".
                job_info = _durable_job_status(rec)
            if job_info is None:
                return {"ok": False, "state": "unknown",
                        "message_id": message_id, "session": rec["session"],
                        "error": "peer job is no longer tracked: %s" % rec.get("job")}
            if job_info.get("state") == "error":
                rec["state"] = "error"
                rec["ended"] = job_info.get("ended")
                rec["error"] = job_info.get("error") or "peer job failed"
                _remember(message_id, rec)
                return {"ok": False, "state": "error",
                        "message_id": message_id, "session": rec["session"],
                        "job": rec.get("job"), "ended": rec.get("ended"),
                        "error": rec["error"]}
            # The peer was busy at dispatch — fail fast instead of blocking
            # until the caller's own wait timeout expires.
            if job_info.get("state") == "busy":
                rec["state"] = "error"
                rec["ended"] = job_info.get("ended")
                rec["error"] = job_info.get("error") or "peer is busy"
                _remember(message_id, rec)
                return {"ok": False, "state": "error",
                        "message_id": message_id, "session": rec["session"],
                        "job": rec.get("job"), "ended": rec.get("ended"),
                        "error": rec["error"]}
        from longrun.core import server
        sess = server.load_session(rec["session"]) or {}
        msgs = sess.get("messages") or []
        from longrun.core import events as _events
        active = _events.active_info(rec["session"])
        active_token = (active or {}).get("tok")
        if active_token is not None:
            rec["observed_active"] = True
            if rec.get("active_token") is None:
                rec["active_token"] = active_token
        tail = msgs[int(rec.get("before_messages") or 0):]
        if rec.get("mode") == "turn":
            # A subjob-tagged send has NO `job_info`: its conclusion is the
            # subjob's durable state machine (terminal handled above; open here).
            completed = bool(job_info) and job_info.get("state") == "done"
        else:
            completed = (rec.get("active_token") is not None
                         and active_token is None)
        if rec.get("state") == "done":
            completed = True
        if completed:
            rec["state"] = "done"
            rec["ended"] = (rec.get("ended") or
                            (job_info or {}).get("ended") or time.time())
            # ONE reader for one session: the peer's turn and the same session
            # read through `stores.turn_reply` used to disagree — a finish
            # envelope followed by a closure-gate round gave the caller the
            # round, not the declared result.
            from longrun.memory.stores import turn_reply
            reply = turn_reply(tail)
            rec["reply"] = reply
            _remember(message_id, rec)
            return {"ok": True, "state": "done",
                    "message_id": message_id, "session": rec["session"],
                    "job": rec.get("job"), "ended": rec.get("ended"),
                    "reply": reply,
                    "stdout": ("peer completed; response follows:\n" + reply
                               if reply else "peer completed without a final text reply")}
        if caller_session:
            # 8b96d68f741a: steer-aware wait (mirrors subagent.collect). On a
            # pending steer for the CALLER return early WITHOUT dropping the
            # _SENDS record — the message_id stays valid and waitable.
            try:
                from longrun.util import steering as _steering
                _pending = _steering.has_steer(caller_session)
            except Exception:  # noqa: BLE001 — a steer check must never break the wait
                _pending = False
            if _pending:
                return {"ok": True, "state": "running", "steer_pending": True,
                        "message_id": message_id, "session": rec["session"],
                        "job": rec.get("job"),
                        "stdout": ("steer pending — peer still running. Act on "
                                   "the steer now; wait again with this "
                                   "message_id to collect the reply.")}
        if time.monotonic() >= deadline:
            return {"ok": True, "state": "running",
                    "message_id": message_id, "session": rec["session"],
                    "stdout": ("peer is still working. Continue your own work, inspect "
                               "with sessions.read, then wait again with "
                               "this message_id.")}
        time.sleep(min(0.25, max(0.0, deadline - time.monotonic())))


def abort(target, by="", reason=""):
    """HARD abort the target's live run: chat turn + background runs.

    Steer redirects, abort stops — separate flags, separate verbs. The
    permission ran BEFORE this call, in the caller.

    2026-12-31: records a DURABLE stop (`mark_stopped`), not only the in-process
    flag, so the stop survives a `systemctl restart` (which used to erase the
    flag and let boot re-fire the turn). `by`/`reason` are the attribution.
    """
    target = str(target or "").strip()
    if not target:
        return {"ok": False, "error": "session required"}
    from longrun.util import steering as _steering
    from longrun.core import api_v02 as _api
    _steering.mark_stopped(target, by=by, reason=reason or "delegate_stop")
    aborted = _api.abort_all_runs(only_session=target)
    _tail = ("%d live run(s) aborted" % len(aborted)) if aborted else "no live background run"
    return {"ok": True, "session": target, "aborted_runs": aborted,
            "stdout": "stop[%s]: durable stop recorded; %s" % (target, _tail)}
