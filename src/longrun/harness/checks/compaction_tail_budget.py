#!/usr/bin/env python3
"""Compaction tail budget — required continuity is not optional retention.

Source: Unified Harness Protocol, "Context Compaction: Triggers, Tail Budgets,
and History Boundaries" (Dec-2026 frontier sweep, 2027-01-01 round), and the
Hermes lean-tail failure it cites: a token-bounded cut widened
unconditionally to satisfy a recent-message count floor reached 54,818
protected tail tokens against a 10,000-token budget. The lesson is a
separation, not a single number:

  * a REQUIRED last-user anchor (plus its atomic tool group) may exceed the
    tail budget — that is a visible continuity exception, by design;
  * OPTIONAL retained history must stay under an explicit ceiling
    (budget x factor) — an optional block over the ceiling is a different
    defect, and the two must never be merged into one metric, or a
    legitimate overrun conceals unbounded optional retention.

Longrun's hybrid tail (`core/httpapi._hybrid_tail`) expands the verbatim
window backwards to a token floor bounded by the window cap, but its stats
report one tail number: required and optional tokens are not separated, so
an oversized optional tail is indistinguishable from a continuity exception.
This module is that missing measurement — a caller-supplied tail record in,
a deterministic verdict out.

  * `audit(record)`   — required vs optional tokens, the optional ceiling,
                        the last-user anchor, atomic tool pairs.
  * `advise(profile)` — map a harness profile onto the tail-budget gaps.

Pure: dicts/lists in, findings out; inputs never mutated; never raises.
"""
from __future__ import annotations

FORMAT = "longrun-compaction-tail-budget/1"

VERDICTS = ("bounded", "continuity-exception", "unbounded-optional",
            "broken-continuity", "insufficient-data", "missing-protections")

#: Default optional ceiling multiplier over the tail budget (UHP: 1.5x).
DEFAULT_OPTIONAL_FACTOR = 1.5


def _num(value):
    try:
        v = float(value)
    except Exception:  # noqa: BLE001 — a missing/non-numeric value is "no value"
        return None
    return v if v == v and v not in (float("inf"), float("-inf")) else None


def _truthy(value):
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "required", "ok")
    return bool(value)


def _tokens(msg):
    """Token count of one message: explicit `tokens`, else a char estimate."""
    n = _num(msg.get("tokens"))
    if n is not None:
        return max(0.0, n)
    content = msg.get("content")
    if isinstance(content, str):
        return float(len(content) // 4)
    if content is not None:
        # Non-string content (content parts, tool payloads) still occupies
        # the window; estimate from its serialized length, never 0.
        return float(len(repr(content)) // 4)
    return 0.0


def _rows(record):
    rows, _dropped, _tokens = _raw_rows(record)
    return rows


def _raw_rows(record):
    """(dict rows, dropped non-dict count, their estimated tokens).

    Non-dict rows are never silently dropped (review warning): they are
    counted here so audit can flag them and charge their tokens, instead
    of undercounting the tail into a false bounded verdict.
    """
    rec = record if isinstance(record, dict) else {}
    rows = rec.get("messages") or rec.get("tail") or rec.get("kept")
    if isinstance(record, list):
        rows = record
    if not isinstance(rows, list):
        return [], 0, 0.0
    dicts = [m for m in rows if isinstance(m, dict)]
    dropped = [m for m in rows if not isinstance(m, dict)]
    return dicts, len(dropped), float(sum(len(repr(m)) // 4 for m in dropped))


def _is_required(index, last_user_idx, is_tool_row):
    """Structural requiredness: the last-user anchor and its tool group.

    A caller's own ``required=True`` flag is deliberately NOT trusted:
    trusting it would let any optional history launder itself into a
    continuity exception (pinned: 'caller required flag cannot launder
    optional history'). Only position in the tail counts.
    """
    if last_user_idx is None:
        return False
    return index == last_user_idx or (index > last_user_idx and is_tool_row)


def audit(record):
    """The tail-budget verdict over one kept-verbatim tail."""
    rec = record if isinstance(record, dict) else {}
    rows, dropped_n, dropped_tokens = _raw_rows(record)
    findings = []
    if dropped_n:
        findings.append({"kind": "unreadable-tail-rows",
                         "detail": "%d non-dict tail row(s) cannot be classified; %g estimated tokens charged to optional retention" % (dropped_n, dropped_tokens)})
    if not rows:
        findings.append({"kind": "no-tail",
                         "detail": "record carries no kept tail to audit"})
        # Same schema as the final return on every path (review finding 2):
        # consumers must not see keys appear/disappear by verdict.
        return {"format": FORMAT, "verdict": "insufficient-data",
                "tail_budget_tokens": None, "optional_ceiling_tokens": None,
                "required_tokens": 0.0, "optional_tokens": 0.0,
                "tail_tokens": 0.0, "findings": findings}
    budget = _num(rec.get("tail_budget_tokens") or rec.get("budget_tokens")
                  or rec.get("protected_tail_tokens"))
    if budget is None or budget <= 0:
        findings.append({"kind": "no-tail-budget",
                         "detail": "no positive tail budget declared; the tail is unbounded by construction"})
        _tail = sum(_tokens(m) for m in rows) + dropped_tokens
        return {"format": FORMAT, "verdict": "insufficient-data",
                "tail_budget_tokens": None, "optional_ceiling_tokens": None,
                "required_tokens": 0.0, "optional_tokens": _tail,
                "tail_tokens": _tail,
                "findings": findings}
    factor = _num(rec.get("optional_ceiling_factor")) or DEFAULT_OPTIONAL_FACTOR
    if factor <= 0:
        factor = DEFAULT_OPTIONAL_FACTOR
    ceiling = budget * factor

    last_user_idx = None
    for i, m in enumerate(rows):
        if str(m.get("role") or "").strip().lower() == "user":
            last_user_idx = i
    if last_user_idx is None:
        findings.append({"kind": "missing-last-user-anchor",
                         "detail": "tail carries no user message: the active request was folded away"})

    required = optional = dropped_tokens
    seen_calls = set()
    seen_results = set()
    call_rows = []
    for i, m in enumerate(rows):
        kind = str(m.get("kind") or m.get("type") or "").strip().lower()
        role = str(m.get("role") or "").strip().lower()
        if kind in ("tool_call", "tool_use", "function_call") or role in ("tool_call", "tool_calls"):
            cid = str(m.get("call_id") or m.get("id") or "")
            if cid:
                seen_calls.add(cid)
                call_rows.append((i, cid))
            else:
                # Anonymous tool rows cannot be paired: flag, never ignore
                # (review finding 3 — a split anonymous pair was invisible).
                findings.append({"kind": "broken-tool-pair", "index": i,
                                 "detail": "tool call without call_id/id: atomic pairing cannot be verified"})
        elif kind in ("tool_result", "tool_response", "function_response") or role in ("tool", "tool_result", "function"):
            cid = str(m.get("call_id") or m.get("tool_call_id") or m.get("id") or "")
            if cid:
                seen_results.add(cid)
                if cid not in seen_calls:
                    findings.append({"kind": "broken-tool-pair", "index": i,
                                     "detail": "tool result kept without its call: the tail cut an atomic tool group"})
            else:
                findings.append({"kind": "broken-tool-pair", "index": i,
                                 "detail": "tool result without call_id/id: atomic pairing cannot be verified"})
        _tk = kind in ("tool_call", "tool_use", "function_call", "tool_result", "tool_response", "function_response") or role in ("tool", "tool_call", "tool_calls", "tool_result", "function")
        if _is_required(i, last_user_idx, _tk):
            required += _tokens(m)
        else:
            optional += _tokens(m)

    for i, cid in call_rows:
        if cid not in seen_results:
            findings.append({"kind": "broken-tool-pair", "index": i, "detail": "tool call kept without its result: the tail cut an atomic tool group"})
    if optional > ceiling:
        findings.append({"kind": "optional-over-ceiling",
                         "detail": "optional retained history %g tokens exceeds the %gx ceiling %g"
                                   % (optional, factor, ceiling)})
    continuity = required > budget
    if continuity:
        findings.append({"kind": "required-over-budget",
                         "detail": "required continuity %g tokens exceeds the %g budget: a visible continuity exception, not optional retention"
                                   % (required, budget)})

    kinds = {f["kind"] for f in findings}
    # Precedence: broken-continuity wins the single verdict field; any
    # simultaneous optional-over-ceiling stays visible in findings.
    if kinds & {"missing-last-user-anchor", "broken-tool-pair", "unreadable-tail-rows"}:
        verdict = "broken-continuity"
    elif "optional-over-ceiling" in kinds:
        verdict = "unbounded-optional"
    elif continuity:
        verdict = "continuity-exception"
    else:
        verdict = "bounded"
    return {"format": FORMAT, "verdict": verdict,
            "tail_budget_tokens": budget, "optional_ceiling_tokens": ceiling,
            "required_tokens": required, "optional_tokens": optional,
            "tail_tokens": required + optional, "findings": findings}


def advise(profile):
    """Map a harness profile onto the tail-budget protections it lacks."""
    p = profile if isinstance(profile, dict) else {}
    gaps = []
    checks = (
        ("separates_required_from_optional", "required continuity measured separately from optional retention"),
        ("has_optional_ceiling", "an explicit ceiling on optional retained history (budget x factor)"),
        ("preserves_last_user_anchor", "the last user message kept verbatim as a continuity anchor"),
        ("keeps_tool_pairs_atomic", "tool call/result pairs kept or folded atomically, never split"),
        ("reports_continuity_exceptions", "continuity exceptions reported separately from optional overruns"),
    )
    for key, label in checks:
        if not _truthy(p.get(key)):
            gaps.append({"kind": "missing-protection", "protection": key,
                         "detail": "no %s" % label})
    # Separate copies: findings/gaps must not alias one list (finding 5).
    return {"format": FORMAT,
            "verdict": "bounded" if not gaps else "missing-protections",
            "findings": list(gaps), "gaps": list(gaps)}
