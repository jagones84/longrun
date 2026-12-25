#!/usr/bin/env python3
"""Latency budget — a p95 turn-latency ceiling the harness can breach loudly.

Source: the carried gap `G-02` (2026-12-22 frontier, re-checked 2026-12-25):
the harness accounts tokens and cost (`model/costs.py`) but no turn latency, so
a saturated router or a slow provider presents as a user-visible stall, not an
alarm. This is the report-only half — a caller-supplied record of turn
latencies in, a deterministic percentile budget verdict out.

  * `percentile(values, p)` — the p-th percentile by linear interpolation.
  * `stats(turns)` — count / mean / p50 / p95 / p99 / max over a turn list.
  * `budget(record)` — the stats plus a verdict against `p95_budget_ms`.
  * `saturation(record)` — the individual turns that breach the ceiling.
  * `advise(profile)` — map a harness profile onto the failure modes.

Pure: a caller-supplied record in; numbers and a verdict out. No live clock,
no server — the record carries `latency_ms` per turn, so the measure is
reproducible from a transcript rather than sampled from the running loop.
"""
from __future__ import annotations

FORMAT = "longrun-latency-budget/1"
DEFAULT_P95_MS = 30000.0
SMALL_SAMPLE = 20


def _turns(record):
    return [t for t in (record or {}).get("turns") or [] if isinstance(t, dict)]


def _num(value):
    """A finite float, or None (bool/str/NaN are not a latency)."""
    if isinstance(value, bool):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if f == f else None


def percentile(values, p):
    """The p-th percentile (0..100) of `values` by linear interpolation."""
    xs = sorted(v for v in (_num(x) for x in values or []) if v is not None)
    if not xs:
        return None
    if len(xs) == 1:
        return round(xs[0], 3)
    try:
        p = float(p)
    except (TypeError, ValueError):
        p = 0.0
    p = min(100.0, max(0.0, p))
    rank = (p / 100.0) * (len(xs) - 1)
    lo = int(rank)
    hi = min(lo + 1, len(xs) - 1)
    return round(xs[lo] + (xs[hi] - xs[lo]) * (rank - lo), 3)


def stats(turns):
    """count / mean / p50 / p95 / p99 / max over a list of turn dicts."""
    lat = [x for x in (_num(t.get("latency_ms")) for t in turns or []) if x is not None]
    if not lat:
        return {"format": FORMAT, "count": 0, "mean": None,
                "p50": None, "p95": None, "p99": None, "max": None}
    return {"format": FORMAT, "count": len(lat),
            "mean": round(sum(lat) / len(lat), 3),
            "p50": percentile(lat, 50), "p95": percentile(lat, 95),
            "p99": percentile(lat, 99), "max": round(max(lat), 3)}


def _ceiling(record, p95_budget_ms):
    try:
        value = p95_budget_ms if p95_budget_ms is not None \
            else (record or {}).get("p95_budget_ms")
        return float(value) if value is not None else DEFAULT_P95_MS
    except (TypeError, ValueError):
        return DEFAULT_P95_MS


def budget(record, p95_budget_ms=None):
    """The latency stats plus a verdict against the p95 ceiling."""
    ceiling = _ceiling(record, p95_budget_ms)
    s = stats(_turns(record))
    findings = []
    if s["count"] == 0:
        findings.append({"kind": "no-turns",
                         "why": "a budget needs at least one recorded turn"})
        return {"format": FORMAT, "stats": s, "p95_budget_ms": ceiling,
                "verdict": "insufficient-data", "over_by_ms": None,
                "findings": findings}
    p95 = s["p95"]
    over = round(p95 - ceiling, 3)
    verdict = "within-budget" if p95 <= ceiling else "over-budget"
    if verdict == "over-budget":
        findings.append({"kind": "p95-breach", "why":
                         "p95 %.3fms exceeds the %.3fms ceiling" % (p95, ceiling)})
    if s["count"] < SMALL_SAMPLE:
        findings.append({"kind": "small-sample", "why":
                         "a p95 over fewer than %d turns is a trend, not a figure"
                         % SMALL_SAMPLE})
    return {"format": FORMAT, "stats": s, "p95_budget_ms": ceiling,
            "verdict": verdict, "over_by_ms": over if over > 0 else 0.0,
            "findings": findings}


def saturation(record, p95_budget_ms=None):
    """The individual turns that breach the ceiling, worst first (top 10)."""
    ceiling = _ceiling(record, p95_budget_ms)
    rows = []
    for t in _turns(record):
        lat = _num(t.get("latency_ms"))
        if lat is not None and lat > ceiling:
            rows.append({"turn": t.get("turn"), "latency_ms": round(lat, 3),
                         "over_ms": round(lat - ceiling, 3)})
    rows.sort(key=lambda r: r["over_ms"], reverse=True)
    return {"format": FORMAT, "p95_budget_ms": ceiling, "breaches": len(rows),
            "worst": rows[:10]}


def advise(profile):
    """Map a harness profile onto the failure modes a latency budget catches."""
    p = profile or {}
    have = {str(k) for k, v in p.items() if v}
    findings = []
    checks = (
        ("records_turn_latency", "no-latency-trace",
         "record per-turn latency_ms, or no percentile can be computed"),
        ("has_p95_budget", "no-budget",
         "set p95_budget_ms so a breach is an alarm, not a guess"),
        ("separates_ttft_decode", "no-latency-split",
         "split time-to-first-token from decode: they saturate differently"),
        ("pins_concurrency", "no-concurrency",
         "a p95 without a pinned concurrency is not comparable across runs"),
        ("measures_enough_turns", "small-sample",
         "a p95 needs enough turns; fewer is a trend only"),
    )
    for key, kind, why in checks:
        if key not in have:
            findings.append({"kind": kind, "why": why})
    return {"format": FORMAT, "findings": findings}
