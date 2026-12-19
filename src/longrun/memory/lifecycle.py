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

_BUDGET_STOPS = ("budget", "goal_budget", "step_budget", "wall", "timeout",
                 "max_steps")
_USER_STOPS = ("user_stop", "user_abort", "user_pivot")
_BLOCKED_STOPS = ("blocked", "delegation_failed", "blocked_repeat")
_STALE_STOPS = ("no_progress", "stalled", "stale", "loop")
_INCOMPLETE_STOPS = ("incomplete", "open_todos", "goal_incomplete")
_ERROR_STOPS = ("error", "model_error")


def end_class(outcome, stop_reason, goal=None, running=False):
    """The ONE correct-end identifier for a finished (or in-flight) turn."""
    if running:
        return END_RUNNING
    stop = str(stop_reason or "").strip().lower()
    out = str(outcome or "").strip().lower()
    if out in ("error", "failed") or stop in _ERROR_STOPS:
        return END_ERROR
    if stop == "goal_reached":
        return (END_GOAL_REACHED if (goal or {}).get("verified")
                else END_GOAL_UNVERIFIED)
    if stop in ("goal_unverified", "goal_unverified_retry"):
        return END_GOAL_UNVERIFIED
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
    if not stop:
        return END_IDLE
    return stop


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
    return {"objective": str(rec.get("objective") or "")[:400],
            "status": st.get("effective_status") or rec.get("status") or "none",
            "turns": int(rec.get("turns") or 0),
            "steps": int(prog.get("steps") or 0),
            "open": int(prog.get("open") or 0),
            "done": int(prog.get("done") or 0),
            "unproven": int(prog.get("unproven") or 0),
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
        return {"total": 0, "open": 0, "done": 0, "doing": 0}
    return {"total": len(nodes),
            "open": sum(1 for n in nodes if n.get("status") in open_statuses),
            "done": sum(1 for n in nodes if n.get("status") == "done"),
            "doing": sum(1 for n in nodes if n.get("status") == "doing")}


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
            "failure_cause": rec.get("failure_cause"),
            "ended_at": rec.get("ended"),
            "duration_s": rec.get("duration_s"),
            "iterations": rec.get("iterations"),
            "steps": rec.get("steps")}


def snapshot(sid, sess=None):
    """The live lifecycle parameters of ONE session (pure read, never raises)."""
    sid = str(sid or "").strip()
    if not sid:
        return {}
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
                             (last or {}).get("stop_reason"), goal, running),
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
