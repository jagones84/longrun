#!/usr/bin/env python3
"""Session lifecycle as LIVE parameters on the session object (J16.1).

One read model for "how is this session doing": running/idle, the turn in
flight, the durable goal and its plan progress, the todo counters and how the
last turn ENDED (a typed correct-end identifier). `snapshot()` is pure-read and
is stamped on the session DOCUMENT at every write (`stores.save_session`), so
the parameters travel with the session's own lifecycle; the `sessions`
namespace exposes them (`sessions.lifecycle`, and `sessions.peek` carries the
block), so an agent in ANOTHER session can interview any session WITHOUT
reading its transcript.
"""
import os
import time

#: Correct-end identifiers — why (or how) a session's last turn ended.
END_GOAL_REACHED = "goal_reached"          # goal verified by the independent check
END_GOAL_UNVERIFIED = "goal_unverified"    # complete list, goal NOT verified
END_INCOMPLETE = "incomplete"              # stopped with open work
END_BUDGET = "budget"                      # round / wall-clock / step budget
END_USER_STOP = "user_stop"                # the operator (or a stop call)
END_ERROR = "model_error"                  # the model call failed
END_BLOCKED = "blocked"                    # a blocker / failed delegation
END_NO_PROGRESS = "no_progress"            # the loop lost the work
END_RUNNING = "running"                    # a turn is in flight right now
END_IDLE = "idle"                          # no turn recorded yet
END_OTHER = "other"                        # a stop the vocabulary does not know

_BUDGET_STOPS = ("budget", "goal_budget", "step_budget", "wall", "timeout",
                 "max_steps")
_USER_STOPS = ("user_stop", "user_abort", "user_pivot")
_BLOCKED_STOPS = ("blocked", "delegation_failed", "blocked_repeat",
                  "same_call_repeat", "failed_repeat")
_STALE_STOPS = ("no_progress", "stalled", "stale", "loop")
_INCOMPLETE_STOPS = ("incomplete", "open_todos", "goal_incomplete")
_ERROR_STOPS = ("error", "model_error", "empty_reply")


def is_blocked_stop(stop_reason):
    """True when a stop reason falls in the BLOCKED bucket (anti-loop caps,
    delegation failures). ONE predicate for every supervisor: the keepgoing
    supervisor already honours it, and since 2026-12-21 (autodebug
    20261220-1405) the closure verifier's CONTINUE path consults it too —
    a blocking stop outranks an "incomplete work" verdict, because the
    relaunch re-arms the very cap that just fired."""
    return end_class(None, stop_reason) == END_BLOCKED


def end_class(outcome, stop_reason, goal=None, running=False, goal_turn=None):
    """The ONE correct-end identifier for a finished (or in-flight) turn."""
    if running:
        return END_RUNNING
    stop = str(stop_reason or "").strip().lower()
    out = str(outcome or "").strip().lower()
    # The GOAL verdict comes first: a goal_reached turn whose ledger row also says
    # `outcome=error` (a bookkeeping failure after the check passed) is still a
    # reached/unverified goal, never a model error.
    if stop == "empty_reply":
        return END_ERROR
    if stop == "goal_reached":
        # 46f8c2b9c0e8: goal_reached is also the plain-turn "task list empty"
        # token. Only a GOAL turn's goal_reached may be unverified; an
        # explicit non-goal turn is work complete. goal_turn=None (legacy
        # callers/pins) keeps the goal semantics byte-identically.
        if goal_turn is False:
            return END_GOAL_REACHED
        _g = goal or {}
        # 2026-12-28: stale verified with complete=False / steps=0 is NOT reached.
        _bad = (_g.get("complete") is False
                or ("steps" in _g and _g.get("steps") is not None
                    and int(_g.get("steps") or 0) <= 0))
        return (END_GOAL_REACHED if (_g.get("verified") and not _bad)
                else END_GOAL_UNVERIFIED)
    if stop in ("goal_unverified", "goal_unverified_retry"):
        return END_GOAL_UNVERIFIED
    # An EXPLICIT stop reason outranks a generic `outcome=error`: a turn that hit
    # its budget or was stopped by the operator also records outcome=error, and
    # calling that a model error hid the real cause.
    if stop in _INCOMPLETE_STOPS:
        return END_INCOMPLETE
    if stop in _BUDGET_STOPS:
        return END_BUDGET
    if stop in _USER_STOPS:
        return END_USER_STOP
    if stop in _BLOCKED_STOPS:
        return END_BLOCKED
    if stop in _STALE_STOPS:
        return END_NO_PROGRESS
    if stop in _ERROR_STOPS or out in ("error", "failed"):
        return END_ERROR
    if not stop:
        return END_IDLE
    # A stop this vocabulary does not know becomes a typed bucket: the identifier
    # is a closed set a coordinator keeps in its head, never a raw ledger string.
    return END_OTHER


def _turn(sid):
    """The in-flight turn registration (`{started_at, last_event_at}`) or None."""
    try:
        from longrun.core import events
        info = events.active_info(sid) or {}
    except Exception:  # noqa: BLE001 — a probe must never raise
        return None
    if not info:
        return None
    return {"started_at": info.get("t0") or info.get("ts"),
            "last_event_at": info.get("ts")}


def _goal(sid):
    """The durable goal summary (objective, status, plan counts, verdict)."""
    try:
        from longrun.plan import goal as goal_mod
        st = goal_mod.status(sid) or {}
    except Exception:  # noqa: BLE001
        return None
    rec = st.get("goal") or {}
    prog = st.get("progress") or {}
    ver = st.get("verification") or {}
    if not rec and not prog.get("total"):
        return None
    def _i(v):
        try:
            return int(v or 0)
        except (TypeError, ValueError):
            return 0
    return {"objective": str(rec.get("objective") or "")[:400],
            "status": st.get("effective_status") or rec.get("status") or "none",
            "turns": _i(rec.get("turns")),
            "steps": _i(prog.get("steps")),
            "open": _i(prog.get("open")),
            "done": _i(prog.get("done")),
            "unproven": _i(prog.get("unproven")),
            "complete": bool(prog.get("complete")),
            "verified": bool(ver.get("verified")),
            "missing": [str(m)[:200] for m in (ver.get("missing") or [])][:5]}


def _todos(sid):
    """Counts over the task list the session already owns (never the transcript)."""
    try:
        from longrun.plan import taskgraph
        g = taskgraph.load(sid) or {}
        nodes = taskgraph.plan_nodes(g)
        open_statuses = taskgraph.OPEN_STATUSES
    except Exception:  # noqa: BLE001
        return {"total": 0, "open": 0, "done": 0, "doing": 0, "other": 0}
    # `open_statuses` contains "doing", so a plain membership count made
    # open+doing+done exceed `total`; `open` is the not-yet-started remainder.
    # `other` carries every remaining status (cancelled/failed/...), so the four
    # counters always sum to `total` instead of silently losing rows.
    open_n = sum(1 for n in nodes if n.get("status") in open_statuses
                 and n.get("status") != "doing")
    done_n = sum(1 for n in nodes if n.get("status") == "done")
    doing_n = sum(1 for n in nodes if n.get("status") == "doing")
    return {"total": len(nodes), "open": open_n, "done": done_n,
            "doing": doing_n, "other": max(0, len(nodes) - open_n - done_n - doing_n)}


def _last_end(sid):
    """The run ledger's record of the last turn (outcome/stop/cause/counters)."""
    try:
        from longrun.model import runmetrics
        rec = runmetrics.get(sid) or {}
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(rec, dict) or not rec:
        return None
    return {"outcome": rec.get("outcome"),
            "stop_reason": rec.get("stop_reason"),
            "goal_turn": rec.get("goal_turn"),
            "failure_cause": rec.get("failure_cause"),
            "ended_at": rec.get("ended"),
            "duration_s": rec.get("duration_s"),
            "iterations": rec.get("iterations"),
            "steps": rec.get("steps")}


_LIVE_ROW_MEMO: dict[str, tuple] = {}


def _ledger_stamp(sid):
    """The run-ledger file's (mtime_ns, size) so a repeated listing parses nothing."""
    try:
        from longrun.model import runmetrics
        st = os.stat(runmetrics.path(sid))
        return (st.st_mtime_ns, st.st_size)
    except Exception:  # noqa: BLE001 — no ledger = "(0, 0)", still a valid stamp
        return None


def live_row(sid):
    """{status, end} computed from the LIVE stores for a session list row.

    The stamped `lifecycle` on the document is only as fresh as the last
    `save_session`, and a turn records its ledger row AFTER that save — so an
    `end=` read off the document reported the PREVIOUS turn. One cheap ledger
    read (plus the goal only for a goal verdict), never the transcript.
    """
    sid = str(sid or "").strip()
    if not sid:
        return None
    try:
        # `list_sessions` calls this per row on every UI poll, so the ledger read is
        # memoised by the ledger file's own stamp: a poll that changes nothing costs
        # one stat, never a JSON parse.
        turn = _turn(sid)      # an in-memory registry read, cheaper than a stat
        _stamp = (_ledger_stamp(sid), bool(turn))
        _memo = _LIVE_ROW_MEMO.get(sid)
        if _memo and _memo[0] == _stamp:
            return dict(_memo[1])
        last = _last_end(sid)
        goal = None
        # The same normalisation `end_class` applies: a differently-cased ledger
        # stop must not make the list row disagree with the snapshot.
        if str((last or {}).get("stop_reason") or "").strip().lower() == "goal_reached":
            goal = _goal(sid)
        row = {"status": "running" if turn else "idle",
               "end": end_class((last or {}).get("outcome"),
                                (last or {}).get("stop_reason"), goal,
                                bool(turn),
                                goal_turn=(last or {}).get("goal_turn"))}
        if len(_LIVE_ROW_MEMO) > 512:      # bounded: a listing never grows without end
            _LIVE_ROW_MEMO.clear()
        _LIVE_ROW_MEMO[sid] = (_stamp, dict(row))
        return row
    except Exception:  # noqa: BLE001 — a list row must never break on a probe
        return None


def live_end(sid):
    """The LIVE end identifier on its own (see `live_row`)."""
    row = live_row(sid)
    return row.get("end") if row else None


def snapshot(sid, sess=None):
    """The live lifecycle parameters of ONE session (pure read, never raises)."""
    try:
        return _snapshot(sid, sess)
    except Exception:  # noqa: BLE001 — a probe must never break its caller
        return {"session": str(sid or "").strip(), "status": END_IDLE,
                "end": END_IDLE, "turn": None, "goal": None,
                "todos": {"total": 0, "open": 0, "done": 0, "doing": 0,
                          "other": 0},
                "last_end": None, "at": round(time.time(), 3)}


def _snapshot(sid, sess=None):
    turn = _turn(sid)
    running = bool(turn)
    goal = _goal(sid)
    last = _last_end(sid)
    return {"session": sid,
            "status": "running" if running else "idle",
            "turn": turn,
            "goal": goal,
            "todos": _todos(sid),
            "last_end": last,
            "end": end_class((last or {}).get("outcome"),
                             (last or {}).get("stop_reason"), goal, running,
                             goal_turn=(last or {}).get("goal_turn")),
            "at": round(time.time(), 3)}


def render(life):
    """Compact human/model text of a snapshot (the `sessions.lifecycle` output)."""
    life = life or {}
    if not life.get("session"):
        return "LIFECYCLE: (unknown session)"
    lines = ["LIFECYCLE %s — status=%s end=%s"
             % (life.get("session"), life.get("status"), life.get("end"))]
    t = life.get("turn")
    if t:
        lines.append("turn: started_at=%s last_event_at=%s"
                     % (t.get("started_at"), t.get("last_event_at")))
    g = life.get("goal")
    if g:
        lines.append("goal: status=%s verified=%s complete=%s steps=%d open=%d "
                     "done=%d unproven=%d turns=%d"
                     % (g.get("status"), g.get("verified"), g.get("complete"),
                        g.get("steps") or 0, g.get("open") or 0,
                        g.get("done") or 0, g.get("unproven") or 0,
                        g.get("turns") or 0))
        if g.get("objective"):
            lines.append("objective: %s" % g["objective"][:200])
        for m in (g.get("missing") or []):
            lines.append("  missing: %s" % m)
    else:
        lines.append("goal: none")
    td = life.get("todos") or {}
    lines.append("todos: total=%d open=%d doing=%d done=%d"
                 % (td.get("total") or 0, td.get("open") or 0,
                    td.get("doing") or 0, td.get("done") or 0))
    le = life.get("last_end")
    if le:
        lines.append("last_end: outcome=%s stop_reason=%s failure_cause=%s "
                     "iterations=%s steps=%s duration_s=%s"
                     % (le.get("outcome"), le.get("stop_reason"),
                        le.get("failure_cause"), le.get("iterations"),
                        le.get("steps"), le.get("duration_s")))
    return "\n".join(lines)
