#!/usr/bin/env python3
"""OTel GenAI semantic-conventions mapping. Pure.

Source: Dec-2026 observability surveys (2026-12-16 round):
- OpenTelemetry GenAI semconv 2026: traces `invoke_agent -> chat +
  execute_tool`, attributes `gen_ai.request.model`,
  `gen_ai.usage.input_tokens/output_tokens`, `gen_ai.response.finish_reasons`,
  `gen_ai.system_instructions`, `gen_ai.input.messages`,
  `gen_ai.output.messages`; metrics `gen_ai.client.operation.duration`,
  `gen_ai.client.token.usage` filtered by `gen_ai.request.model /
  gen_ai.token.type`.
- Native exporters: VS Code Copilot, OpenAI Codex (OTel metrics/log events),
  Claude Code (metrics/logs + trace beta); viewer: Aspire Dashboard OTLP +
  GenAI visualizer.
- Langfuse Dec 2026 (now ClickHouse): deterministic trace ids from a seed,
  agent-graph view inferred from timings/nesting, standard OTel context.

Longrun mapping: `model/otel_tracing.py` exports true OTel spans locally and
`harness/conversation_health.py` derives deterministic trace ids + W3C
traceparent — but spans carry Longrun-local names/attributes, not the GenAI
semconv. This module is the pure mapping half: Longrun span -> semconv name +
attributes + metric records. The exporter owns emission; this module owns the
decision. Pure: dicts in, dicts out; never raises.

Status (2026-12-25): wired — `util/tracing.py` `RunTrace` now calls this
module: `RunTrace.semconv()` maps the run's span name + attributes, the root
OTel span records `gen_ai.usage.input_tokens/output_tokens`, and
`get_run_trace()` exposes an additive `genai` key. The wiring is additive and
fail-open, so a missing/partial OTel SDK never breaks a trace.
`model/otel_tracing.py` still owns emission; this module owns the mapping
decision.
"""

from __future__ import annotations

FORMAT = "longrun-genai-semconv/1"

# Canonical 2026 span-name ladder: agent entry -> model chat -> tool exec.
SPAN_NAMES = ("invoke_agent", "chat", "execute_tool")

_ATTR_ALLOW = (
    "gen_ai.request.model",
    "gen_ai.usage.input_tokens",
    "gen_ai.usage.output_tokens",
    "gen_ai.response.finish_reasons",
    "gen_ai.system_instructions",
    "gen_ai.input.messages",
    "gen_ai.output.messages",
    "gen_ai.token.type",
    "longrun.run_id",
    "longrun.session_id",
)


def span_name(kind=None):
    """Map a Longrun span kind to the GenAI semconv span name. Pure."""
    try:
        k = str(kind or "").strip().lower()
    except Exception:
        return "chat"
    if k in ("agent", "invoke_agent", "run", "turn"):
        return "invoke_agent"
    if k in ("tool", "execute_tool", "tool_call", "function"):
        return "execute_tool"
    return "chat"


def attributes(model=None, input_tokens=None, output_tokens=None,
               finish_reasons=None, system_instructions=None,
               run_id=None, session_id=None, extra=None):
    """Build a semconv attribute dict. Drops unknowns; never raises."""
    out = {}
    try:
        if model:
            out["gen_ai.request.model"] = str(model)[:256]
        if input_tokens is not None:
            out["gen_ai.usage.input_tokens"] = int(input_tokens)
        if output_tokens is not None:
            out["gen_ai.usage.output_tokens"] = int(output_tokens)
        if finish_reasons:
            try:
                reasons = [str(r)[:64] for r in list(finish_reasons)][:8]
            except Exception:
                reasons = [str(finish_reasons)[:64]]
            out["gen_ai.response.finish_reasons"] = reasons
        if system_instructions:
            out["gen_ai.system_instructions"] = str(system_instructions)[:4000]
        if run_id:
            out["longrun.run_id"] = str(run_id)[:128]
        if session_id:
            out["longrun.session_id"] = str(session_id)[:128]
        for k, v in dict(extra or {}).items():
            if k in _ATTR_ALLOW and k not in out:
                out[k] = v if isinstance(v, (int, float, bool, str, list)) else str(v)[:1024]
    except Exception:  # noqa: BLE001 — attribute mapping is best-effort; partial attrs still usable
        pass
    return out


def metric_records(model=None, input_tokens=0, output_tokens=0,
                   duration_ms=None):
    """Build `gen_ai.client.token.usage` + `gen_ai.client.operation.duration`
    metric records. Pure; counters a peer aggregates."""
    try:
        m = str(model or "unknown")[:256]
    except Exception:
        m = "unknown"
    try:
        it = max(0, int(input_tokens or 0))
    except Exception:
        it = 0
    try:
        ot = max(0, int(output_tokens or 0))
    except Exception:
        ot = 0
    recs = [
        {"name": "gen_ai.client.token.usage", "model": m,
         "gen_ai.token.type": "input", "value": it},
        {"name": "gen_ai.client.token.usage", "model": m,
         "gen_ai.token.type": "output", "value": ot},
    ]
    if duration_ms is not None:
        try:
            # The semconv metric is defined in SECONDS; the input is ms.
            recs.append({"name": "gen_ai.client.operation.duration",
                         "model": m, "value": float(duration_ms) / 1000.0,
                         "unit": "s"})
        except Exception:  # noqa: BLE001 — duration is optional; token counters stand alone
            pass
    return {"format": FORMAT, "records": recs}


def join_key(trace_id=None, run_id=None):
    """Stable join key for eval pipelines: deterministic trace id wins,
    run id is the fallback. Pure."""
    try:
        tid = str(trace_id or "").strip().lower()
    except Exception:
        tid = ""
    if len(tid) == 32 and tid != "0" * 32 and all(
            ch in "0123456789abcdef" for ch in tid):
        return {"format": FORMAT, "key": tid, "source": "trace_id"}
    try:
        rid = str(run_id or "").strip()
    except Exception:
        rid = ""
    return {"format": FORMAT, "key": rid, "source": "run_id"}
