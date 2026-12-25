#!/usr/bin/env python3
"""Harness adaptation — does a model failure mode have an adaptation, and what would it save?

Source: Yang, Zhao, Wu and Kaestner, *Better Harnesses, Smaller Models: Building
90% Cheaper Agents via Automated Harness Adaptation* (arXiv:2607.08938,
2026-07-09, CMU). Finding: a small model recovers nearly 90% of a frontier
model's task performance at ~4% of the inference cost when the *harness* — not
the model — is adapted to the model's own failure modes (loop traps, schema
errors, premature stops). The cheaper lever is the adaptation, not a bigger
model, and the adaptation is only worth its work where a failure mode the
harness ALREADY emits a signal for has a fix.

  * `adapt(record)` — per observed failure mode: the harness adaptation that
    addresses it, whether that removes the reason to escalate to a premium
    tier, and a note. An unknown mode is reported `unmapped`, not guessed.
  * `saving(record)` — the calls a mapped adaptation can recover and the
    premium spend they represent, from a cheap and a premium per-call cost.
  * `advise(profile)` — map a harness profile onto the adaptations it lacks.

Pure: a caller-supplied failure histogram in; adaptations, a recoverable-call
count and a spend estimate out. The failure vocabulary is the harness's OWN
(`failed_repeat`, `schema_errors`, `premature_stop`): an adaptation the harness
emits no signal for cannot be priced. The saving assumes each recovered call
would otherwise have run on the premium tier, and says so in its `assumption`.
"""
from __future__ import annotations

FORMAT = "longrun-adaptation/1"

# (failure mode, failure kind, capability key, harness adaptation,
#  removes the reason to escalate a tier, why).
ADAPTATIONS = (
    ("failed_repeat", "loop-trap", "caps_repeat_calls",
     "cap repeated identical calls and inject a `continue` nudge carrying the last error",
     True,
     "a looping cheap model is rescued in place instead of re-run on a premium tier"),
    ("schema_errors", "schema-repair", "repairs_schema",
     "repair the tool arguments once (`schema_retries`) instead of failing the call",
     True,
     "a schema error is a formatting fault, not a reasoning one: the cheap model fixes it"),
    ("premature_stop", "stop-guard", "guards_premature_stop",
     "detect an answer-now stop before the goal is met and re-prompt with the open todo",
     True,
     "a skipped step is re-asked of the same cheap model, not escalated"),
)

_MAP = {row[0]: row for row in ADAPTATIONS}


def _counts(record):
    """The failure-mode histogram: {mode: count}, integer counts only."""
    raw = (record or {}).get("failures") or {}
    out = {}
    for mode, n in raw.items():
        if isinstance(n, bool) or not isinstance(n, (int, float)):
            continue
        if n > 0:
            out[str(mode)] = int(n)
    return out


def _num(value):
    """A finite float, or None (bool/str/NaN are not a cost)."""
    if isinstance(value, bool):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if f == f else None


def adapt(record):
    """Per observed failure mode, the adaptation that addresses it, or `unmapped`."""
    counts = _counts(record)
    rows, unmapped = [], []
    for mode in sorted(counts):
        row = _MAP.get(mode)
        if row is None:
            unmapped.append(mode)
            rows.append({"mode": mode, "count": counts[mode], "kind": "unmapped",
                         "adaptation": None, "removes_escalation": False,
                         "why": "no harness adaptation is known for this failure mode"})
        else:
            _, kind, _cap, fixing, removes, why = row
            rows.append({"mode": mode, "count": counts[mode], "kind": kind,
                         "adaptation": fixing, "removes_escalation": bool(removes),
                         "why": why})
    findings = []
    if not counts:
        findings.append({"kind": "no-failure-signal",
                         "why": "the record carries no failure-mode counts to map"})
    if unmapped:
        findings.append({"kind": "unmapped-failure",
                         "why": "%d failure mode(s) have no adaptation: %s"
                                % (len(unmapped), ", ".join(unmapped))})
    return {"format": FORMAT, "rows": rows, "mapped": len(rows) - len(unmapped),
            "unmapped": len(unmapped), "findings": findings}


def saving(record):
    """The recoverable calls and the premium spend a mapped adaptation can avoid."""
    cheap = _num((record or {}).get("cheap_cost"))
    premium = _num((record or {}).get("premium_cost"))
    recoverable = 0
    for mode, count in _counts(record).items():
        row = _MAP.get(mode)
        if row is not None and row[4]:
            recoverable += count
    findings, verdict = [], "no-mapped-failure"
    if cheap is None or premium is None:
        findings.append({"kind": "no-cost-input",
                         "why": "cheap_cost and premium_cost are both required to price the saving"})
        verdict = "insufficient-data"
        premium_avoided = net = None
    else:
        premium_avoided = round(recoverable * premium, 6)
        net = round(recoverable * max(premium - cheap, 0.0), 6)
        if recoverable == 0:
            findings.append({"kind": "nothing-recoverable",
                             "why": "no observed failure mode maps to an adaptation that removes escalation"})
        elif net > 0:
            verdict = "saving-available"
        else:
            verdict = "no-saving"
    return {"format": FORMAT, "recoverable_calls": recoverable,
            "premium_cost_avoided": premium_avoided, "net_saved": net,
            "assumption": "each recovered call would otherwise have run on the premium tier",
            "verdict": verdict, "findings": findings}


def advise(profile):
    """Map a harness profile onto the adaptations it is missing."""
    have = {str(k) for k, v in (profile or {}).items() if v}
    findings = []
    for _mode, kind, cap, _fixing, _removes, why in ADAPTATIONS:
        if cap not in have:
            findings.append({"kind": kind, "why": why})
    return {"format": FORMAT, "findings": findings}
