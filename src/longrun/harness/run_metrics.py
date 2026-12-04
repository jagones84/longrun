#!/usr/bin/env python3
"""Per-run operational metrics — DERIVED, never stored twice.

Source: the `@aish_reganti` agentic-system-design video, observability layer
(S-2026-12-04-005: context precision/recall, tool-selection accuracy, tool success
and retry rate, cost per resolution) and arXiv:2605.23950 (harness-aware
trajectory metrics). Longrun already WRITES the raw material — the session record
(`harness/record.py`: steps, tool, ok, exit_code, args_keys, args_digest) and the
per-run ledger (`model/runmetrics.py`: outcome, failure_cause, tokens, usd) — so
this module only DERIVES the design-layer numbers from those two owners. It
stores nothing, so there is no second truth.

Formats: `longrun-run-metrics/1`.
"""
from __future__ import annotations

FORMAT = "longrun-run-metrics/1"


def _num(value, default=None):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def derive(record, ledger=None):
    """The design-layer metrics for one run/session, from a record + a ledger.

    `record` is a `harness.record.build()` dict (or its stored form); `ledger` is
    a `runmetrics.get()` dict. Both are optional and independent — whatever is
    present is used, an absent input never invents a number.
    """
    rec = record if isinstance(record, dict) else {}
    steps = [s for s in (rec.get("steps") or []) if isinstance(s, dict)]
    led = ledger if isinstance(ledger, dict) else {}
    budget = rec.get("budget") if isinstance(rec.get("budget"), dict) else {}

    calls = len(steps)
    failures = [s for s in steps if s.get("ok") is False]
    ok = calls - len(failures)
    distinct = sorted({str(s.get("tool")) for s in steps if s.get("tool")})
    # A retry is a step that re-uses the SAME tool right after that tool failed —
    # the design layer's "retry rate", read off the trajectory, not a counter.
    retries = 0
    for prev, cur in zip(steps, steps[1:]):
        if cur.get("tool") and cur.get("tool") == prev.get("tool") and prev.get("ok") is False:
            retries += 1

    usd = _num(led.get("usd", budget.get("usd")))
    tokens = led.get("tokens", budget.get("tokens"))
    return {
        "schema": FORMAT,
        "run_id": rec.get("run_id"),
        "session_id": rec.get("session_id"),
        "tool_calls": calls,
        "tool_success": ok,
        "tool_failures": len(failures),
        "tool_success_rate": round(ok / calls, 3) if calls else None,
        "distinct_tools": distinct,
        "distinct_tool_count": len(distinct),
        "retries": retries,
        "retry_rate": round(retries / calls, 3) if calls else None,
        "steps": calls,
        "seconds": budget.get("seconds"),
        "tokens": tokens,
        "usd": usd,
        "cost_per_step": round(usd / calls, 6) if (usd and calls) else None,
        "outcome": led.get("outcome"),
        "stop_reason": led.get("stop_reason"),
        "failure_cause": led.get("failure_cause"),
    }


def for_id(rid):
    """Metrics for a run OR session id. None when nothing at all is known.

    The ledger (`runmetrics`) is keyed by SESSION; the `runs` table has no session
    column, so a RUN id cannot reach it. A run id therefore falls back to its own
    trace (`tracing.get_run_trace`), which still carries the run's tokens, cost and
    status even without tool steps. Fail-safe: any error returns None rather than
    raising into an HTTP handler.
    """
    if not rid:
        return None
    try:
        from longrun.harness import record as record_mod
        from longrun.model import runmetrics
        from longrun.util import tracing

        ledger = runmetrics.get(rid)
        rec = record_mod.load(rid)
        if rec is None:
            rec = record_mod.build(rid)
        if ledger or (rec and rec.get("steps")):
            return derive(rec, ledger)
        trace = tracing.get_run_trace(rid)
        if not trace:
            return None
        led = {"tokens": (trace.get("tokens_in") or 0) + (trace.get("tokens_out") or 0),
               "usd": trace.get("cost_usd"), "outcome": trace.get("status"),
               "stop_reason": None, "failure_cause": None}
        out = derive({"run_id": rid}, led)
        out["kind"] = trace.get("kind")
        return out
    except Exception:  # noqa: BLE001 — metrics are additive, never break a request
        return None
