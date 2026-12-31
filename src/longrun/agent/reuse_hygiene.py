"""Reuse hygiene gate — enforcement of the canonical reset-before-delegate rule.

The RULE lives only in agent.prompts (pin b10c20261229). This module is the
ENGINE door: before a launch targets an EXISTING session, read its ledger
(threads.outline + the task graph): FIRST -> allow silently; SAME topic -> allow;
UNRELATED -> REFUSE with {ok:False, error, code} naming sessions.reset; an
explicit reuse='as_is' overrides and is RECORDED. An unreadable ledger refuses
(fail-closed) — a read that cannot prove the session is empty must not silently
pass a stale reuse.
"""
import collections
import re
import threading
import time

_LOCK = threading.Lock()
#: Bounded: the audit answers "was this override used in this process"; the
#: durable copy rides the event ledger (`reuse_hygiene.override`), so a restart
#: loses nothing that mattered and an override loop cannot grow without bound.
_OVERRIDES = collections.deque(maxlen=200)
CODE = "reuse_hygiene_reset_required"
_STOP = {"the", "and", "for", "with", "into", "from", "that", "this", "then",
         "than", "over", "under", "about"}


def _tokens(text):
    return {t for t in re.findall(r"[a-z0-9_./-]{3,}", str(text or "").lower())
            if t not in _STOP}


def recorded_overrides():
    with _LOCK:
        return [dict(x) for x in _OVERRIDES]


#: A delivered peer message opens a ledger group too (threads._feed treats a
#: non-steer user item as a turn request). Such a group is MAIL, not prior work:
#: a session that was only sent a steer has NOT been used yet, and refusing it as
#: "unrelated" blocked a fresh teammate the moment it was messaged (measured
#: 2026-12-30: 70f44a706742 L3-L7 failed, the session held one steer envelope).
_INBOUND_PREFIX = "[message from session "


def _is_mail(group):
    """True when a ledger group holds ONLY delivered peer mail, no real work.

    A group with NO substantive content (no request, no digest segment) is not
    work either — counting an empty group as a used session refused a launch
    for a session that had done nothing.
    """
    req = str(group.get("req") or "").strip()
    if req:
        return req.startswith(_INBOUND_PREFIX)
    segs = [s.strip() for s in str(group.get("digest") or "").split(" \u00b7 ") if s.strip()]
    if not segs:
        return True
    return all(s.startswith(_INBOUND_PREFIX) for s in segs)


def _read_state(sid):
    from longrun.memory import threads as _th
    groups = _th.outline(sid) or []
    labels = []
    from longrun.plan import taskgraph as _tg
    g = _tg.load(sid) or {}
    for n in _tg.plan_nodes(g):
        if n.get("label"):
            labels.append(str(n["label"]))
    groups = [g for g in groups if not _is_mail(g)]
    return groups, labels


def _recent_text(groups, labels):
    parts = list(labels)
    for g in groups[-5:]:
        for k in ("req", "title", "summary", "digest"):
            if g.get(k):
                parts.append(str(g[k]))
    return " ".join(parts)[:4000]


def _same_topic(aim_tokens, prior_tokens):
    """Too similar to be a fresh topic: >=2 shared distinctive tokens.

    A SHORT aim (1-2 tokens, e.g. "build it") cannot reach two overlaps, so one
    shared token suffices there — otherwise a legitimate continuation was
    refused. A long aim keeps the stricter bar: this gate's whole purpose is to
    fail CLOSED on a stale reuse, and a false refusal costs one `sessions.reset`
    call while a false allow silently reuses a stale context.
    """
    overlap = aim_tokens & prior_tokens
    if len(overlap) >= 2:
        return overlap
    if len(aim_tokens) <= 2 and len(overlap) >= 1:
        return overlap
    return set()


def check_reuse(session_id, aim, reuse=None, reader=None):
    sid = str(session_id or "").strip()
    aim = str(aim or "")
    if not sid:
        return {"ok": False, "code": CODE, "session": "",
                "verdict": "no_session",
                "error": "reuse hygiene: no session id to inspect — refusing launch"}
    if reuse == "as_is":
        rec = {"session": sid, "aim": aim[:200], "override": "as_is",
               "at": round(time.time(), 3)}
        with _LOCK:
            _OVERRIDES.append(rec)
        try:
            from longrun.core import events as _events
            _events.publish("reuse_hygiene.override", session=sid, aim=aim[:200])
        except Exception:  # noqa: BLE001 — the record is best-effort, never a gate
            pass
        return {"ok": True, "verdict": "override", "override": "as_is",
                "recorded": True, "session": sid}
    try:
        groups, labels = (reader(sid) if reader else _read_state(sid))
    except Exception as exc:  # noqa: BLE001 — fail-closed, never a pass
        return {"ok": False, "code": CODE, "session": sid, "verdict": "unreadable",
                "error": ("reuse hygiene: cannot read session %s ledger (%s) — "
                          "refusing launch; call sessions.reset {session:%s} "
                          "(or sessions.compact) then relaunch" % (sid, exc, sid))}
    n = len(groups or [])
    if not n and not labels:
        return {"ok": True, "verdict": "first", "session": sid, "turns": 0}
    overlap = _same_topic(_tokens(aim), _tokens(_recent_text(groups or [], labels)))
    if overlap:
        return {"ok": True, "verdict": "same", "session": sid, "turns": n,
                "overlap": sorted(overlap)}
    return {"ok": False, "code": CODE, "session": sid, "verdict": "unrelated", "turns": n,
            "error": ("reuse hygiene: session %s holds %d turn(s) on an unrelated "
                      "topic — call sessions.reset {session:%s} (or sessions.compact) "
                      "then relaunch" % (sid, n, sid))}
