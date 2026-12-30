"""Reuse hygiene gate — enforcement of canonical reset-before-delegate rule.

Rule lives only in agent.prompts (pin b10c20261229). This module is engine door:
before launch targets EXISTING session, read peek ledger (threads.outline + todos):
 FIRST -> allow silent; SAME topic -> allow; UNRELATED/stale -> REFUSE dict
 {ok:False,error,code} naming sessions.reset; reuse='as_is' override recorded.
Unreadable ledger refuses (fail-closed).
"""
import re, threading, time
_LOCK = threading.Lock()
_OVERRIDES = []
CODE = "reuse_hygiene_reset_required"
_STOP = {"the","and","for","with","into","from","that","this","then","than","over","under","about"}

def _tokens(text):
    return {t for t in re.findall(r"[a-z0-9_./-]{3,}", str(text or "").lower()) if t not in _STOP}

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
    """True when a ledger group holds ONLY delivered peer mail, no real turn."""
    req = str(group.get("req") or "").strip()
    if req:
        return req.startswith(_INBOUND_PREFIX)
    segs = [s.strip() for s in str(group.get("digest") or "").split(" \u00b7 ") if s.strip()]
    return bool(segs) and all(s.startswith(_INBOUND_PREFIX) for s in segs)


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
        for k in ("req","title","summary","digest"):
            if g.get(k):
                parts.append(str(g[k]))
    return " ".join(parts)

def check_reuse(session_id, aim, reuse=None, reader=None):
    sid = str(session_id or "").strip()
    aim = str(aim or "")
    if reuse == "as_is":
        rec = {"session": sid, "aim": aim[:200], "override": "as_is", "at": round(time.time(),3)}
        with _LOCK:
            _OVERRIDES.append(rec)
        return {"ok": True, "verdict": "override", "override": "as_is", "recorded": True, "session": sid}
    try:
        groups, labels = (reader(sid) if reader else _read_state(sid))
    except Exception as exc:
        return {"ok": False, "code": CODE, "session": sid, "verdict": "unreadable",
                "error": ("reuse hygiene: cannot read session %s ledger (%s) — refusing launch; call sessions.reset {session:%s} (or sessions.compact) then relaunch" % (sid, exc, sid))}
    n = len(groups or [])
    if not n and not labels:
        return {"ok": True, "verdict": "first", "session": sid, "turns": 0}
    overlap = _tokens(aim) & _tokens(_recent_text(groups or [], labels))
    if len(overlap) >= 2:
        return {"ok": True, "verdict": "same", "session": sid, "turns": n, "overlap": sorted(overlap)}
    return {"ok": False, "code": CODE, "session": sid, "verdict": "unrelated", "turns": n,
            "error": ("reuse hygiene: session %s holds %d turn(s) on an unrelated topic — call sessions.reset {session:%s} (or sessions.compact) then relaunch" % (sid, n, sid))}
