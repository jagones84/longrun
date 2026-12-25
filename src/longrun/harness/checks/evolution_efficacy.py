#!/usr/bin/env python3
"""Evolution efficacy — did a landed harness edit actually move a metric?

Source: the carried gap `G-01` (2026-12-22 frontier, re-checked 2026-12-25):
the self-evolution evaluators (`harness_evolution`, `harness_update_gate`,
`experiment_ledger`) *judge* a candidate edit but never report the observed
effect of an edit that LANDED. A self-evolution zone whose effect is never
measured is a mechanism without evidence.

  * `delta(before, after)` — `after - before` on a fixed task set, or None.
  * `efficacy(record)` — per-edit deltas, the improved/regressed/flat split,
    the net effect and a verdict.
  * `regression(record)` — only the edits whose measured effect went backwards.
  * `advise(profile)` — map a harness profile onto the failure modes.

Pure: a caller-supplied record in; deltas and a verdict out. Each edit carries
`before` and `after` scores on the SAME held-out task set (higher is better),
so the delta is comparable across edits only when the set is fixed — the
module reports the set name back so a caller can see a set change.
"""
from __future__ import annotations

FORMAT = "longrun-evolution-efficacy/1"


def _edits(record):
    return [e for e in (record or {}).get("edits") or [] if isinstance(e, dict)]


def _num(value):
    """A finite float, or None (bool/str/NaN are not a score)."""
    if isinstance(value, bool):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if f == f else None


def delta(before, after):
    """`after - before` for one edit, or None when either side is unmeasured."""
    b, a = _num(before), _num(after)
    if b is None or a is None:
        return None
    return round(a - b, 6)


def efficacy(record, min_delta=0.0):
    """Per-edit deltas plus the improved/regressed/flat split and a verdict."""
    try:
        eps = abs(float(min_delta))
    except (TypeError, ValueError):
        eps = 0.0
    rows, improved, regressed, flat, unmeasured = [], 0, 0, 0, 0
    for e in _edits(record):
        d = delta(e.get("before"), e.get("after"))
        if d is None:
            unmeasured += 1
            rows.append({"id": e.get("id"), "metric": e.get("metric"),
                         "delta": None, "verdict": "unmeasured"})
        elif d > eps:
            improved += 1
            rows.append({"id": e.get("id"), "metric": e.get("metric"),
                         "delta": d, "verdict": "improved"})
        elif d < -eps:
            regressed += 1
            rows.append({"id": e.get("id"), "metric": e.get("metric"),
                         "delta": d, "verdict": "regressed"})
        else:
            flat += 1
            rows.append({"id": e.get("id"), "metric": e.get("metric"),
                         "delta": d, "verdict": "flat"})
    measured = improved + regressed + flat
    net = round(sum(r["delta"] for r in rows if r["delta"] is not None), 6)
    findings = []
    if measured == 0:
        findings.append({"kind": "no-measured-edit",
                         "why": "no edit carries both a before and an after score"})
        verdict = "insufficient-data"
    elif net > eps:
        verdict = "net-positive"
    elif net < -eps:
        verdict = "net-negative"
    else:
        verdict = "neutral"
    if regressed:
        findings.append({"kind": "regression",
                         "why": "%d edit(s) measured a lower score after landing"
                                % regressed})
    return {"format": FORMAT, "set": (record or {}).get("set"),
            "edits": rows, "measured": measured, "improved": improved,
            "regressed": regressed, "flat": flat, "unmeasured": unmeasured,
            "net_delta": net, "verdict": verdict, "findings": findings}


def regression(record, min_delta=0.0):
    """Only the edits whose measured effect went backwards, worst first."""
    try:
        eps = abs(float(min_delta))
    except (TypeError, ValueError):
        eps = 0.0
    rows = []
    for e in _edits(record):
        d = delta(e.get("before"), e.get("after"))
        if d is not None and d < -eps:
            rows.append({"id": e.get("id"), "metric": e.get("metric"),
                         "before": _num(e.get("before")), "after": _num(e.get("after")),
                         "delta": d})
    rows.sort(key=lambda r: r["delta"])
    return {"format": FORMAT, "regressions": len(rows), "edits": rows}


def advise(profile):
    """Map a harness profile onto the failure modes of an unmeasured loop."""
    p = profile or {}
    have = {str(k) for k, v in p.items() if v}
    findings = []
    checks = (
        ("records_before_after", "no-effect-trace",
         "record a before and an after score on the SAME set, or no delta exists"),
        ("pins_task_set", "unstable-set",
         "a delta is comparable only across a fixed held-out task set"),
        ("measures_landed_edits", "judges-only",
         "judging a candidate is not measuring the effect of a landed one"),
        ("keeps_a_control", "no-control",
         "without a control arm a gain can be sampling, not the edit"),
        ("reports_regressions", "no-regression-watch",
         "an edit that lowers the score must be visible, not averaged away"),
    )
    for key, kind, why in checks:
        if key not in have:
            findings.append({"kind": kind, "why": why})
    return {"format": FORMAT, "findings": findings}
