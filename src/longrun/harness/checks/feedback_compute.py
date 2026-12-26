#!/usr/bin/env python3
"""Feedback compute — Effective Feedback Compute (EFC) as a harness scaling axis.

Source: Wang, Zhang, Xu et al., *Scaling Laws for Agent Harnesses via Effective
Feedback Compute* (arXiv:2605.29682, 2026-05-28, HIT). Finding: raw test-time
expenditure (tokens, tool calls, wall time, cost) cannot distinguish useful
feedback from redundant or unstable interaction. EFC credits feedback only when
it is *informative, valid, non-redundant and retained*; harness efficiency
`eta = EFC / Craw` measures the raw-to-effective conversion, and task-demand
normalisation `EFC / Dtask` measures feedback sufficiency. On real traces where
raw compute has near-zero or negative fit, `NRS-EFC/Dtask` reaches R2 = 0.93.

The target has no such coordinate: it counts tokens and cost but never asks
whether the spend bought feedback that changed a later decision. This is the
report-only half — a caller-supplied trace of feedback items in, a deterministic
coordinate out:

  * `score(record)` — EFC: how many feedback items are informative AND valid AND
    non-redundant AND retained, plus the per-flag pass counts.
  * `efficiency(record)` — `eta = EFC / Craw`, the raw-to-effective conversion.
  * `demand(record)` — `EFC / Dtask`, feedback sufficiency against task demand.
  * `advise(profile)` — map a harness profile onto the missing feedback signals.

Pure: a caller-supplied record in; numbers and a verdict out. A record with no
feedback items is `insufficient-data`, never a silent green.
"""
from __future__ import annotations

import math

FORMAT = "longrun-feedback-compute/1"
REQUIRED = ("informative", "valid", "non_redundant", "retained")


def _items(record):
    return [t for t in (record or {}).get("feedback") or [] if isinstance(t, dict)]


def _num(value):
    """A finite, non-negative float, or None (bool/str/NaN/inf/negative are not a compute figure)."""
    if isinstance(value, bool):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) and f >= 0 else None


def score(record):
    """EFC: the feedback items that are informative, valid, non-redundant AND retained."""
    items = _items(record)
    by_flag = {k: 0 for k in REQUIRED}
    efc = 0
    for t in items:
        ok = True
        for k in REQUIRED:
            if bool(t.get(k)):
                by_flag[k] += 1
            else:
                ok = False
        if ok:
            efc += 1
    findings = []
    if not items:
        findings.append({"kind": "no-feedback",
                         "why": "an EFC coordinate needs at least one feedback item"})
        verdict = "insufficient-data"
    else:
        verdict = "sufficient" if efc > 0 else "no-effective-feedback"
    return {"format": FORMAT, "feedback": len(items), "efc": efc,
            "by_flag": by_flag, "verdict": verdict, "findings": findings}


def efficiency(record):
    """`eta = EFC / Craw`: how much raw compute converted into effective feedback."""
    raw = _num((record or {}).get("raw_compute"))
    s = score(record)
    findings = []
    if raw is None or raw <= 0:
        findings.append({"kind": "no-raw-compute",
                         "why": "raw_compute (tokens or tool calls) is required to form eta"})
        return {"format": FORMAT, "efc": s["efc"], "raw_compute": raw,
                "eta": None, "verdict": "insufficient-data", "findings": findings}
    eta = round(s["efc"] / raw, 6)
    verdict = "efficient" if eta > 0 else "wasted"
    if s["verdict"] == "insufficient-data":
        verdict = "insufficient-data"
    return {"format": FORMAT, "efc": s["efc"], "raw_compute": raw, "eta": eta,
            "verdict": verdict, "findings": findings}


def demand(record):
    """`EFC / Dtask`: feedback sufficiency relative to the task's demand."""
    d = _num((record or {}).get("task_demand"))
    s = score(record)
    findings = []
    if d is None or d <= 0:
        findings.append({"kind": "no-task-demand",
                         "why": "task_demand is required to normalise EFC"})
        return {"format": FORMAT, "efc": s["efc"], "task_demand": d,
                "ratio": None, "verdict": "insufficient-data", "findings": findings}
    ratio = round(s["efc"] / d, 6)
    verdict = "task-sufficient" if ratio >= 1.0 else "task-starved"
    if s["verdict"] == "insufficient-data":
        verdict = "insufficient-data"
    return {"format": FORMAT, "efc": s["efc"], "task_demand": d, "ratio": ratio,
            "verdict": verdict, "findings": findings}


def advise(profile):
    """Map a harness profile onto the feedback signals it does not record."""
    have = {str(k) for k, v in (profile or {}).items() if v}
    findings = []
    checks = (
        ("marks_feedback_informative", "no-informative-flag",
         "tag whether a feedback item changed a later decision"),
        ("validates_feedback", "no-validity-flag",
         "discard feedback that is malformed or contradicts committed state"),
        ("dedupes_feedback", "no-redundancy-flag",
         "collapse repeated or unstable observations before they count"),
        ("tracks_retention", "no-retention-flag",
         "count only feedback retained for later decisions, not transient interaction"),
        ("measures_raw_compute", "no-raw-compute",
         "record raw compute so eta = EFC / Craw can be formed"),
        ("estimates_task_demand", "no-task-demand",
         "estimate task demand so EFC / Dtask reads as sufficiency"),
    )
    for key, kind, why in checks:
        if key not in have:
            findings.append({"kind": kind, "why": why})
    return {"format": FORMAT, "findings": findings}
