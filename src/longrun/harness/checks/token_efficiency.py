#!/usr/bin/env python3
"""Token efficiency — the four SoL-Pi mechanisms that cut recorded token traffic.

Source: Liu, Ye, Gao et al., *SoL-Pi: Recursively Scaling Auto-Research Loops
for Efficient Agent Harness* (arXiv:2609.20519, 2026-09-17, NVIDIA). Finding: at
unattended, around-the-clock scale the harness's token traffic — not model
quality — dominates cost; four mechanisms survive selection and *transfer beyond
their development setting*: Action Fusion (action execution), Online Context
Compact (context compaction), ObservationPack (observation handling) and the
Evidence-Preserving Reducer (delegated reading). On the 51-task EdgeBench they
hold performance comparable to the Pi harness while cutting recorded token
traffic 44.7–49.0% and API cost by about one third.

The target measures no per-mechanism token efficiency. This is the report-only
half — a caller-supplied record of before/after token counts per mechanism in, a
deterministic reduction verdict out:

  * `reduction(record)` — per mechanism: tokens saved and the % cut, plus totals.
  * `saving(record)` — the API cost the token cut represents, from a per-1k rate.
  * `advise(profile)` — map a harness profile onto the mechanisms it lacks.

Pure: a caller-supplied record in; numbers and a verdict out. An unknown
mechanism key is reported `unmapped`, never guessed, and a mechanism the harness
emits no counter for cannot be priced.
"""
from __future__ import annotations

import math

FORMAT = "longrun-token-efficiency/1"

# (mechanism key, SoL-Pi name, the stage it spans, what it cuts).
MECHANISMS = (
    ("action_fusion", "Action Fusion", "action execution",
     "batch independent tool actions into one model step instead of one call per action"),
    ("observation_pack", "ObservationPack", "observation handling",
     "pack and trim each tool observation before it re-enters the context"),
    ("online_context_compact", "Online Context Compact", "context compaction",
     "fold stale turns online instead of one full re-summarise at the threshold"),
    ("evidence_preserving_reducer", "Evidence-Preserving Reducer", "delegated reading",
     "delegate reading to a sub-agent that returns evidence, not raw text"),
)

_NAMES = {row[0]: row for row in MECHANISMS}


def _num(value):
    """A finite, non-negative float, or None (bool/str/NaN/inf/negative are not a token count)."""
    if isinstance(value, bool):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) and f >= 0 else None


def _readings(record):
    """{mechanism: (before, after)} — both finite, non-negative token counts."""
    raw = (record or {}).get("mechanisms") or {}
    out = {}
    for key, val in raw.items():
        if not isinstance(val, dict):
            continue
        before = _num(val.get("before_tokens"))
        after = _num(val.get("after_tokens"))
        if before is None or after is None or before < 0 or after < 0:
            continue
        out[str(key)] = (before, after)
    return out


def reduction(record):
    """Per mechanism: the tokens saved and the % cut, plus the combined totals."""
    rows, unmapped = [], []
    before_total = after_total = 0.0
    for key in sorted(_readings(record)):
        before, after = _readings(record)[key]
        before_total += before
        after_total += after
        saved = before - after
        pct = round(100.0 * saved / before, 3) if before > 0 else None
        row = _NAMES.get(key)
        if row is None:
            unmapped.append(key)
            rows.append({"mechanism": key, "name": None, "stage": None,
                         "cut": None, "before_tokens": round(before, 3),
                         "after_tokens": round(after, 3), "saved_tokens": round(saved, 3),
                         "saving_pct": pct})
        else:
            rows.append({"mechanism": key, "name": row[1], "stage": row[2],
                         "cut": row[3], "before_tokens": round(before, 3),
                         "after_tokens": round(after, 3), "saved_tokens": round(saved, 3),
                         "saving_pct": pct})
    findings = []
    if not rows:
        findings.append({"kind": "no-mechanism-reading",
                         "why": "the record carries no before/after token counts to reduce"})
        verdict = "insufficient-data"
    elif unmapped:
        findings.append({"kind": "unmapped-mechanism",
                         "why": "%d mechanism key(s) match no SoL-Pi mechanism: %s"
                                % (len(unmapped), ", ".join(unmapped))})
        verdict = "reduced" if after_total < before_total else "no-gain"
    else:
        verdict = "reduced" if after_total < before_total else "no-gain"
    total_pct = round(100.0 * (before_total - after_total) / before_total, 3) \
        if before_total > 0 else None
    return {"format": FORMAT, "rows": rows, "unmapped": len(unmapped),
            "before_tokens": round(before_total, 3), "after_tokens": round(after_total, 3),
            "saved_tokens": round(before_total - after_total, 3),
            "saving_pct": total_pct, "verdict": verdict, "findings": findings}


def saving(record):
    """The API cost the token cut represents, from a per-1k-token rate."""
    rate = _num((record or {}).get("cost_per_1k"))
    r = reduction(record)
    findings = []
    if rate is None:
        findings.append({"kind": "no-cost-rate",
                         "why": "cost_per_1k is required to price the token cut"})
        return {"format": FORMAT, "saved_tokens": r["saved_tokens"],
                "cost_per_1k": None, "cost_saved": None,
                "verdict": "insufficient-data", "findings": findings}
    cost_saved = round(r["saved_tokens"] / 1000.0 * rate, 6)
    verdict = "cheaper" if cost_saved > 0 else "no-saving"
    if r["verdict"] == "insufficient-data":
        verdict = "insufficient-data"
    return {"format": FORMAT, "saved_tokens": r["saved_tokens"], "cost_per_1k": rate,
            "cost_saved": cost_saved, "assumption":
            "each saved token would otherwise have been billed at the supplied rate",
            "verdict": verdict, "findings": findings}


def advise(profile):
    """Map a harness profile onto the SoL-Pi mechanisms it is missing."""
    have = {str(k) for k, v in (profile or {}).items() if v}
    findings = []
    for key, name, stage, what in MECHANISMS:
        if key not in have:
            findings.append({"kind": "missing-" + key, "name": name,
                             "stage": stage, "why": what})
    return {"format": FORMAT, "findings": findings}
