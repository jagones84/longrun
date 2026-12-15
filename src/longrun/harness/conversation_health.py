#!/usr/bin/env python3
"""Whole-conversation health — loop / frustration judging + trace join. Pure.

Source: Dec-2026 observability surveys (docs/RESEARCH-frontier-harnesses-2026-12-15.md §5):
- Langfuse Dec 2026: 10 observation types (event, span, generation, agent,
  tool, chain, retriever, evaluator, embedding, guardrail), agent-graph view
  inferred from timings/nesting, W3C trace-context propagation across service
  boundaries, deterministic trace IDs derived from a seed (external request ID)
  so an eval pipeline can recompute the same ID.
- 2026 agent-monitoring shift: whole-conversation judging for failures, loops
  and frustration (not per-call scores); a recurring failure opens a fix PR.

Longrun mapping: `model/otel_tracing.py` exports true OTel spans to the local
SQLite store with graceful fallback — but spans carry NO cross-harness
traceparent, NO observation-type taxonomy, and NOTHING judges a whole
conversation. This module is the pure judging half:

- `trace_id_from_seed(seed)`: deterministic 32-hex trace id from an external
  request id (stable join key for harness-sdk/harness-evals style pipelines).
- `parse_traceparent(header)` / `build_traceparent(trace_id, span_id)`: W3C
  trace-context propagation across A2A handoffs.
- `judge(events)`: loop/frustration verdict over a tool/approval event list —
  repeated identical tool+failure bursts, approval-denied bursts, abort rate.
  Events are plain dicts ({tool, status, ts}); nothing is imported.

Pure: data in, verdicts out; never raises.
"""

from __future__ import annotations

import hashlib
import re
import time

FORMAT = "longrun-conversation-health/1"

OBSERVATION_TYPES = ("event", "span", "generation", "agent", "tool", "chain",
                      "retriever", "evaluator", "embedding", "guardrail")

_TRACEPARENT_RE = re.compile(r"^00-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})$")


def trace_id_from_seed(seed):
    """Derive a deterministic 32-hex trace id from an external request id.

    Any service holding the same seed recomputes the SAME id (Langfuse Dec-2026
    pattern), so production logs, eval suites and A2A peers join without
    passing ids around. Falls back to a time-based id for empty seeds.
    """
    try:
        text = str(seed or "").strip()
    except Exception:
        text = ""
    if not text:
        import random
        rnd = "%s-%s" % (time.time(), random.getrandbits(64))
        return hashlib.sha256(rnd.encode("utf-8")).hexdigest()[:32]
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def build_traceparent(trace_id, span_id="0000000000000001", sampled=True):
    """Build a W3C traceparent header value. Pure; sanitises, never raises."""
    try:
        tid = re.sub(r"[^0-9a-f]", "", str(trace_id or "").lower())
    except Exception:
        tid = ""
    try:
        sid = re.sub(r"[^0-9a-f]", "", str(span_id or "").lower())
    except Exception:
        sid = ""
    if len(tid) != 32 or tid == "0" * 32:
        tid = trace_id_from_seed(tid or "longrun")
    if len(sid) != 16 or sid == "0" * 16:
        sid = "0000000000000001"
    flag = "01" if sampled else "00"
    return "00-%s-%s-%s" % (tid, sid, flag)


def parse_traceparent(header):
    """Parse a W3C traceparent header. Pure.

    Returns {"trace_id", "span_id", "sampled"} or {"error": ...} — never raises,
    so a malformed header from a peer degrades to a fresh local trace.
    """
    try:
        text = str(header or "").strip()
    except Exception:
        return {"format": FORMAT, "error": "not a string"}
    m = _TRACEPARENT_RE.match(text)
    if not m:
        return {"format": FORMAT, "error": "malformed traceparent"}
    tid, sid, flag = m.groups()
    if tid == "0" * 32 or sid == "0" * 16:
        return {"format": FORMAT, "error": "zero ids rejected"}
    return {"format": FORMAT, "trace_id": tid, "span_id": sid,
            "sampled": flag == "01"}


def _event_key(ev):
    try:
        tool = str((ev or {}).get("tool") or "?")
        status = str((ev or {}).get("status") or "?")
        return "%s:%s" % (tool, status)
    except Exception:
        return "?:?"


def judge(events=None, repeat_threshold=3, denied_threshold=3):
    """Judge a whole conversation for loops and frustration. Pure.

    `events`: [{tool, status}] in order (`status`: ok|error|denied|aborted...).
    Signals:
    - `loop`: the same tool+status repeated >= repeat_threshold CONSECUTIVELY
      (supervisor/verifier bounce, Dec-2026 budget-drain pattern).
    - `frustration`: >= denied_threshold denials/aborts anywhere in the window
      (approval rubber-stamp inverse: the human keeps refusing).
    - `abort_rate`: fraction of aborted/error events (0..1, None when empty).

    Returns {"loop": bool, "frustration": bool, "abort_rate": n|None,
    "worst_run": {"key", "count"}, "n": int}. Never raises.
    """
    try:
        seq = list(events or [])
    except Exception:
        seq = []
    n = len(seq)
    if not n:
        return {"format": FORMAT, "loop": False, "frustration": False,
                "abort_rate": None, "worst_run": {"key": None, "count": 0},
                "n": 0}
    try:
        rep = max(1, int(repeat_threshold))
    except (TypeError, ValueError):
        rep = 3
    try:
        den = max(1, int(denied_threshold))
    except (TypeError, ValueError):
        den = 3
    worst = {"key": None, "count": 0}
    run_key, run_len = _event_key(seq[0]), 1
    bad = 0
    denied = 0
    for ev in seq:
        try:
            st = str((ev or {}).get("status") or "")
        except Exception:
            st = ""
        if st in ("error", "aborted", "denied", "failed", "expired"):
            bad += 1
        if st in ("denied", "aborted", "expired"):
            denied += 1
    for ev in seq[1:]:
        key = _event_key(ev)
        if key == run_key:
            run_len += 1
        else:
            if run_len > worst["count"]:
                worst = {"key": run_key, "count": run_len}
            run_key, run_len = key, 1
    if run_len > worst["count"]:
        worst = {"key": run_key, "count": run_len}
    # A single repeated failure burst is the loop; mixed ok/error is not.
    loop = worst["count"] >= rep and (
        worst["key"] is None or worst["key"].split(":")[-1] != "ok"
        or worst["count"] >= rep * 2)
    if worst["key"] is not None and worst["key"].endswith(":ok"):
        loop = worst["count"] >= rep * 2
    return {"format": FORMAT, "loop": bool(loop),
            "frustration": denied >= den,
            "abort_rate": round(bad / n, 4),
            "worst_run": worst, "n": n}
