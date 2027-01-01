"""Matrix tool namespace: cost — query token and embedding cost log aggregates."""
from longrun.model import costs

TOOL_SCHEMAS = {
    "cost.status": {
        "description": (
            "Query LLM token and embedding cost aggregates across sessions or for a single session. "
            "Returns total USD, token counts, call counts, per-model breakdown, and recent calls."
        ),
        "type": "object",
        "properties": {
            "session": {
                "type": "string",
                "description": "Optional session ID. Omit to aggregate across all sessions.",
            },
            "tail": {
                "type": "integer",
                "description": "Max recent calls to include (default 20).",
                "default": 20,
            },
        },
        "required": [],
        "approval": "auto",
    },
}


def execute(args, run_id=None, subtool=None):
    args = args or {}
    sid = str(args.get("session") or "").strip()
    tail = max(1, min(int(args.get("tail") or 20), 200))

    if sid:
        s = costs.summary(sid, tail=tail)
        s["ok"] = True
        s["stdout"] = (
            "session %s: %d calls | in=%d out=%d cached=%d | $%.6f"
            % (sid, s.get("calls", 0), s.get("tokens_in", 0),
               s.get("tokens_out", 0), s.get("cached", 0), s.get("total_usd", 0.0))
        )
        return s

    # Cross-session rollup: ONE owner in model/costs.py (shared with `harness.cost`).
    agg = costs.all_summary(tail=tail)
    agg.update({
        "ok": True,
        "stdout": (
            "all sessions (%d): %d calls | in=%d out=%d cached=%d | $%.6f"
            % (agg.get("sessions_counted", 0), agg.get("calls", 0),
               agg.get("tokens_in", 0), agg.get("tokens_out", 0),
               agg.get("cached", 0), agg.get("total_usd", 0.0))
        ),
    })
    return agg
