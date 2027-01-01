#!/usr/bin/env python3
"""Job live/resuming overlay — the READ MODEL of a job in flight.

Extracted from `orchestrate/jobs.py` (the module crossed the 3000-line cohesion
ratchet): `live_overlay` and its two helpers, moved whole, SAME behaviour.
`jobs.py` imports `live_overlay` from here — there is no second copy.
"""
import time

from longrun.model import context_limits as ctx_limits


_ROSTER_TTL = 2.0
_ROSTER_CACHE = {"at": 0.0, "roster": {}, "loaded": False}


def _roster_cached():
    """`{agent_id: record}` for the overlay, cached for `_ROSTER_TTL` seconds.

    The overlay runs per JOB on every `job.list` and on every poll of `job.wait`;
    reading `agents.json` for each one turned a cheap status check into repeated
    file I/O (evolve.review 2026-12-30). A 2 s TTL keeps the answer live while
    collapsing one page/list into a single load.
    """
    now = time.time()
    if now - float(_ROSTER_CACHE.get("at") or 0.0) < _ROSTER_TTL and _ROSTER_CACHE.get("loaded"):
        return _ROSTER_CACHE["roster"]
    from longrun.agent import agents as _agents_mod
    roster = {a["id"]: a for a in _agents_mod.REGISTRY.list()["agents"]}
    _ROSTER_CACHE["at"] = now
    _ROSTER_CACHE["roster"] = roster
    # an EMPTY roster is a real answer (fresh install): cache it too, so a
    # no-agents store cannot turn every job read into an agents.json load.
    _ROSTER_CACHE["loaded"] = True
    return roster


def best_reply(messages):
    """The most substantial assistant reply of a TURN (JAG-303).

    A turn can END with a short harness-prompted summary ("report the RESULT
    you already have") AFTER the real deliverable. Returning the LAST message
    therefore lost the work — a job aim asking for content got back a one-line
    description of it. The longest assistant message is the one carrying the
    deliverable. Shared with the `dispatch` path via `stores.turn_reply`.
    """
    from longrun.memory import stores
    return stores.turn_reply(messages, longest=True)


def turn_tail(messages, before, sender, subjob, sent=None):
    """This turn's messages: from ITS OWN user message, else from `before`.

    5146ea684a88: the coordinator's plan and synthesis turns carry NO `sender` /
    `subjob` (they are not a delegation to a teammate), so they used to fall
    back to `messages[before:]` — and `before` is captured BEFORE the worker
    takes the turn lock. With an operator turn in flight on that session the
    slice started inside the operator's turn, and the length-based reply pick
    could record the operator's answer as the job's plan or deliverable.
    The turn's own user message carries the EXACT text this call sent, so that
    text is the anchor when nothing else identifies the turn.
    """
    from longrun.util.provenance import strip_sender as _strip_sender
    for i in range(len(messages) - 1, -1, -1):
        m = messages[i] or {}
        if m.get("role") != "user":
            continue
        meta = m.get("meta") or {}
        if subjob and meta.get("subjob") == subjob:
            return messages[i:]
        if not subjob and sender and meta.get("sender") == sender:
            return messages[i:]
        if sent and _strip_sender(m.get("content") or "") == _strip_sender(sent):
            return messages[i:]
    return messages[before:]


def _attempt_fresh(ended):
    """True when a failed attempt is recent enough to still be resolving.

    A step-budget escalation resumes the session AT ONCE, so a genuinely
    resuming attempt is seconds old. Past `job_resuming_window_secs` an agent's
    session busy on something else must not keep an old failure reading
    `resuming` forever. No timestamp = unknown = not fresh (fail closed: the
    verdict stays `failed`).
    """
    try:
        window = float(ctx_limits.limitf("job_resuming_window_secs"))
    except Exception:  # noqa: BLE001 — the bound is best-effort
        window = 3600.0
    try:
        ts = float(ended)
    except (TypeError, ValueError):
        return False
    # `0 <= age` : a timestamp in the FUTURE (clock skew, a hand-edited store)
    # must not stay `resuming` forever — it reads as age 0 (fresh) only within
    # the skew tolerance, beyond which it is not an attempt still resolving.
    age = time.time() - ts
    return ts > 0 and -60.0 <= age <= window


def live_overlay(job):
    """READ MODEL: a `failed` attempt whose SESSION IS STILL LIVE reads `resuming`.

    Register 20261230-1851 (jobs J67/A43 and J66/A10): an attempt that leaves open
    steps ends `failed` in `_one_impl` — and the session can still be MID-TURN,
    because the job record is closed on the worker thread's SSE drain while the
    session worker keeps going and `_redeliver_stranded_steers` starts another turn
    in that same session (core/httpapi.py). The record is never re-opened, so a
    verdict about the FINISHED ATTEMPT was rendered as the CURRENT status: `job.get`
    and `job.wait` said `partial`/`failed` while fresh tool calls landed 88 s after
    the job's `ended`, and an orchestrator that trusted it re-dispatched the same
    work (two writers on one branch).

    So the read model asks the LIVE truth instead of guessing: when the worker's
    session still has a turn in flight (`events.turn_active`), that run and subjob
    read `resuming` and the job reads `resuming`, with the LIVE session id beside
    it — the attempt's own verdict stays under `attempt_state`/`attempt_status` and
    its error text is untouched. A subjob whose session really is idle reads exactly
    as before (`failed` / job `partial`): the overlay fires ONLY on a live session,
    so no failure is ever suppressed.

    BOUNDS (evolve.review, 2026-12-30): the overlay fires ONLY (a) on a job that is
    NOT already finished `done` — a delivered job is never resurrected by a busier
    session — and (b) while the failed attempt is still FRESH (`ended` within
    `job_resuming_window_secs`, default 1 h): with the agent's session later busy
    on unrelated work, an old failed verdict must read failed again, not
    `resuming` forever.

    Read-only: returns a COPY, never mutates the store. Never raises.
    """
    if not isinstance(job, dict):
        return job
    try:
        if str(job.get("status") or "") in ("done", "cancelled", "canceled"):
            return dict(job)
        runs = job.get("runs") or {}
        subs = job.get("subjobs") or {}
        leads = [str(aid) for aid, r in runs.items()
                 if isinstance(r, dict) and str(r.get("state")) == "failed"
                 and _attempt_fresh(r.get("ended"))]
        leads += [str(s.get("agent") or "") for s in subs.values()
                  if isinstance(s, dict) and str(s.get("status")) == "failed"
                  and _attempt_fresh(s.get("ended"))]
        if not leads:
            return dict(job)
        from longrun.core import events as _events
        roster = _roster_cached()
        live_by_agent = {}
        for aid in leads:
            sid = str((roster.get(aid) or {}).get("session") or "")
            if sid and _events.turn_active(sid):
                live_by_agent[aid] = sid
        if not live_by_agent:
            return dict(job)
        out = dict(job)
        _runs = {}
        for aid, r in runs.items():
            r = dict(r) if isinstance(r, dict) else r
            if str(aid) in live_by_agent and isinstance(r, dict):
                r["attempt_state"] = r.get("state")
                r["state"] = "resuming"
                r["live_session"] = live_by_agent[str(aid)]
            _runs[aid] = r
        out["runs"] = _runs
        _subs = {}
        for key, s in subs.items():
            s = dict(s) if isinstance(s, dict) else s
            if (isinstance(s, dict) and str(s.get("status")) == "failed"
                    and str(s.get("agent") or "") in live_by_agent):
                s["attempt_status"] = s.get("status")
                s["status"] = "resuming"
                s["live_session"] = live_by_agent[str(s.get("agent") or "")]
            _subs[key] = s
        out["subjobs"] = _subs
        out["attempt_status"] = job.get("status")
        out["status"] = "resuming"
        out["resuming"] = {"agents": sorted(live_by_agent),
                           "sessions": dict(live_by_agent)}
        return out
    except Exception:  # noqa: BLE001 — a read model must never fail the read
        return job
