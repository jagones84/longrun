"""Promoted tool namespace: cost — read the model-cost ledgers, or reset them.

ONE owner for the numbers is `longrun.model.costs` (the per-session ledger, the
cumulative rollup and the embedding rollup). `cost.status` reads it — one session
or the total across sessions, over any timeframe — and `cost.reset` clears a
session ledger (or every ledger). Both delegate to that module, so the Cost panel,
`/api/costs`, `cost.status` and the daily money stop can never disagree.
"""
import os

from longrun.model import costs

_ACTION_DOC = "status | reset"

_TOOL_DOC = (
    "Read the model-cost ledgers, or reset them. `cost.status` reports ONE session "
    "(a session id, or an A<n> agent code) or the TOTAL across every session over "
    "any `timeframe`; `cost.reset` clears a session ledger (or all of them)."
)

TOOL_SCHEMAS = {
    "cost.status": {
        "description": (
            "Read the model-cost ledger: USD, tokens, calls, the per-model and "
            "per-role breakdown, cost per success and the embedding rollup. "
            "`session` names ONE session (a session id or an A<n> agent code); omit "
            "it for the TOTAL across every session. `timeframe` bounds the read "
            "('all' default, 'today', a relative span like '1h'/'last 2 days'/'7d', "
            "an ISO date/datetime or epoch = from that instant, or a range 'A..B'). "
            "All-time figures come from the ledger's cumulative rollup, so they "
            "survive the rolling call window; `rollup_basis` says where they came "
            "from (stored | derived | window)."
        ),
        "type": "object",
        "properties": {
            "session": {
                "type": "string",
                "description": "one session id (hex) or an A<n> agent code; omit for the total across every session",
            },
            "timeframe": {
                "type": "string",
                "description": "the window: 'all' (default), 'today', a relative span ('1h', 'last 2 days', '7d'), an ISO date/datetime or epoch (from that instant), or a range 'A..B'",
            },
            "tail": {
                "type": "integer",
                "default": 20,
                "description": "max recent calls to include (default 20, max 200)",
            },
        },
        "required": [],
        "approval": "auto",
    },
    "cost.reset": {
        "description": (
            "Clear a model-cost ledger and report what was removed (sessions, calls, "
            "USD). `session` names the ONE session ledger to clear; the literal "
            "'total' clears EVERY session ledger and the embedding cost log. "
            "Destructive and irreversible: the calls stay spent, the record is gone."
        ),
        "type": "object",
        "properties": {
            "session": {
                "type": "string",
                "description": "the session id (or an A<n> agent code) whose ledger to clear, or 'total' for every ledger",
            },
            "target": {
                "type": "string",
                "description": "alias of `session`: a session id or 'total'",
            },
            "timeframe": {
                "type": "string",
                "description": "NOT accepted: a reset clears the whole ledger. Passing one is refused (exit 64) rather than silently wiping everything.",
            },
        },
        "required": [],
        "approval": "required",
    },
}


def _resolve(ref, run_id=None):
    """A session reference -> the ledger's session id.

    Accepts a session id, an A<n> agent code (resolved through the org registry)
    or the caller's own session ('self'/'me'/empty). An unknown reference is
    returned verbatim: the ledger read then answers honestly (0 calls, ledger
    not found) instead of inventing a session.
    """
    ref = str(ref or "").strip()
    if ref.lower() in ("", "self", "me", "current", "this"):
        return str(run_id or "").strip()
    try:
        from longrun.agent.agents import AgentRegistry as _AR
        rec = _AR().resolve(ref)
        key = (rec or {}).get("session") or None
        if key:
            return str(key)
    except Exception:  # noqa: BLE001 — resolution is a fallback, never a crash
        pass
    return ref


def _tail(a):
    try:
        return max(1, min(int(a.get("tail") or 20), 200))
    except (TypeError, ValueError):
        return 20


def _status(a, run_id):
    raw_tf = a.get("timeframe")
    try:
        since, until = costs.parse_timeframe(raw_tf)
    except ValueError as exc:
        msg = "timeframe: %s" % exc
        return {"ok": False, "exit_code": 64, "error": msg, "stdout": msg}
    win = {"raw": str(raw_tf or ""), "since": since, "until": until}
    label = (" [%s]" % win["raw"]) if win["raw"] else ""
    tail = _tail(a)
    ref = str(a.get("session") or a.get("view") or "").strip()
    if ref.lower() in ("total", "all", "all sessions", "*"):
        ref = ""
    if not ref:
        agg = costs.all_summary(since=since, until=until, tail=tail)
        emb = agg.get("embedding") or {}
        agg.update({
            "ok": True, "exit_code": 0, "view": "total", "timeframe": win,
            "stdout": ("cost total%s: %d session(s), %d call(s) | in=%d out=%d "
                       "cached=%d | $%.6f (embedding $%.6f, combined $%.6f)"
                       % (label, agg.get("sessions_counted", 0), agg.get("calls", 0),
                          agg.get("tokens_in", 0), agg.get("tokens_out", 0),
                          agg.get("cached", 0), agg.get("total_usd", 0.0),
                          float(emb.get("total_cost_usd") or 0.0),
                          agg.get("combined_total_usd", 0.0))),
        })
        return agg
    sid = _resolve(ref, run_id)
    if not sid:
        msg = "session needs a session id, an A<n> agent code or 'total'"
        return {"ok": False, "exit_code": 64, "error": msg, "stdout": msg}
    found = os.path.exists(costs.path(sid))
    s = costs.summary(sid, tail=tail, since=since, until=until)
    s.update({
        "ok": True, "exit_code": 0, "view": sid, "timeframe": win,
        "ledger_found": found,
        "stdout": ("cost %s%s: %d call(s) | in=%d out=%d cached=%d | $%.6f%s"
                   % (sid, label, s.get("calls", 0), s.get("tokens_in", 0),
                      s.get("tokens_out", 0), s.get("cached", 0),
                      s.get("total_usd", 0.0),
                      "" if found else " (no ledger file)")),
    })
    return s


def _reset(a, run_id):
    if str(a.get("timeframe") or "").strip():
        # A reset clears the WHOLE ledger: accepting a window would read as a
        # partial wipe while deleting everything. Refuse instead of guessing.
        msg = "reset clears the whole ledger; timeframe applies to cost.status only"
        return {"ok": False, "exit_code": 64, "error": msg, "stdout": msg}
    ref = str(a.get("session") or a.get("target") or a.get("view") or "").strip()
    if not ref:
        msg = "reset needs a session id (or an A<n> agent code) or 'total'"
        return {"ok": False, "exit_code": 64, "error": msg, "stdout": msg}
    if ref.lower() in ("total", "all", "all sessions", "*"):
        res = costs.reset_all()
        try:
            from longrun.memory import costlog
            emb = int(costlog.clear() or 0)
        except Exception:  # noqa: BLE001 — the LLM ledgers are already cleared
            emb = 0
        removed = {"sessions": res["sessions_removed"],
                   "calls": res["calls_removed"],
                   "total_usd": res["total_usd_removed"],
                   "embedding_rows": emb}
        return {"ok": True, "exit_code": 0, "reset": "total", "removed": removed,
                "stdout": ("cleared all cost ledgers: %d session(s), %d call(s) | "
                           "$%.6f | embedding rows %d"
                           % (removed["sessions"], removed["calls"],
                              removed["total_usd"], emb))}
    sid = _resolve(ref, run_id)
    if not sid:
        msg = "reset needs a session id (or an A<n> agent code) or 'total'"
        return {"ok": False, "exit_code": 64, "error": msg, "stdout": msg}
    found = os.path.exists(costs.path(sid))
    snap = costs.summary(sid, tail=1)
    costs.reset(sid)
    removed = {"session": sid, "ledger_found": found,
               "calls": snap.get("calls", 0),
               "total_usd": snap.get("total_usd", 0.0)}
    return {"ok": True, "exit_code": 0, "reset": sid, "removed": removed,
            "stdout": ("cleared cost ledger for session %s: %d call(s) | $%.6f%s"
                       % (sid, removed["calls"], removed["total_usd"],
                          "" if found else " (no ledger file)"))}


def execute(args, run_id=None, subtool=None):
    a = args if isinstance(args, dict) else {}
    st = str(subtool or "status").strip().lower()
    if st in ("status", "total", "view", "show"):
        return _status(a, run_id)
    if st in ("reset", "clear"):
        return _reset(a, run_id)
    return {"ok": False, "exit_code": 64,
            "error": "unknown cost action %r (%s)" % (st, _ACTION_DOC), "stdout": ""}
