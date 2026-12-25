#!/usr/bin/env python3
"""Determinism index — measure the harness's own run-to-run stability.

Source: arXiv:2608.26197, "Harness Engineering for Predictable Agentic Systems:
An Empirical Study of Deterministic Execution Constraints" (round 181). Two
claims drive this module.

  * Run-to-run variance is not a mystery to be wished away but a property to
    be MEASURED: the same fixed task, replayed, either reproduces the same
    execution trace or it does not (§Determinism Index, §Reproducibility Rate).
  * The Determinism Index is a composite over what the harness controls, not
    over the model's prose — plan stability, tool-path consistency,
    state-transition stability and output consistency, equally weighted
    (§derivation); Structured Planning drives three of four cells to 1.000.

  * `plan_stability(record)` — how often every run's plan step sequence agrees.
  * `tool_path_consistency(record)` — the same over the ordered tool calls.
  * `state_transition_stability(record)` — the same over the state sequence.
  * `output_consistency(record)` — the same over the canonical final output.
  * `reproducibility(record)` — the strict fraction matching the modal TRACE.
  * `index(record)` — the four axes (equally weighted) plus the rate.
  * `advise(profile)` — map a harness profile onto the paper's failure modes.

Pure: a caller-supplied replay record in; indices and verdicts out. The record
is a fixed task set replayed as runs, each run carrying `plan`, `tools`,
`states` and `output`; an axis score is the fraction of runs matching that
axis's modal value, so the Determinism Index is the mean of the four and lies
in [0, 1]. The index is meaningful only under a PINNED serving context
(model, params, backend, precision): nondeterminism is partly a serving
property (arXiv:2611.* padding, batch, precision), so this module reports over
a supplied record and never over the live loop.
"""
from __future__ import annotations

import hashlib
import json

FORMAT = "longrun-determinism/1"
AXES = ("plan_stability", "tool_path_consistency",
        "state_transition_stability", "output_consistency")


def _canon(value):
    """A stable JSON text for any JSON-able value, independent of key order."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _digest(value):
    """A short stable digest of one trace element."""
    return hashlib.sha256(_canon(value).encode("utf-8")).hexdigest()[:16]


def _runs(record):
    return [r for r in (record or {}).get("runs") or [] if isinstance(r, dict)]


def _modal(values):
    """(modal digest, agreeing count, n) — ties broken by digest, deterministically.

    `values` is the per-run trace for one axis; a missing element (``None``) is
    its own group, so a run that never recorded the axis cannot agree with one
    that did. With no runs there is no modal value.
    """
    if not values:
        return None, 0, 0
    counts = {}
    for value in values:
        key = _digest(value)
        counts[key] = counts.get(key, 0) + 1
    modal = min(counts, key=lambda key: (-counts[key], key))
    return modal, counts[modal], len(values)


def _axis(record, field, label):
    """One axis: the fraction of runs whose `field` trace equals its modal value."""
    runs = _runs(record)
    values = [r.get(field) for r in runs]
    findings = []
    absent = bool(runs) and all(v is None for v in values)
    if absent:
        findings.append({"kind": "axis-missing", "axis": label,
                         "why": "no run carries a %s trace to compare" % label})
    if 0 < len(runs) < 2:
        findings.append({"kind": "single-run", "axis": label,
                         "why": "one run cannot separate deterministic from lucky"})
    modal, agreeing, n = _modal(values)
    score = 0.0 if absent else (round(agreeing / n, 6) if n else 0.0)
    return {"format": FORMAT, "axis": label, "score": score, "runs": n,
            "agreeing": 0 if absent else agreeing, "modal": modal,
            "findings": findings}


def plan_stability(record):
    """The plan step sequence reproduces across runs of the same task."""
    return _axis(record, "plan", "plan")


def tool_path_consistency(record):
    """The ordered tool-call path reproduces across runs."""
    return _axis(record, "tools", "tool")


def state_transition_stability(record):
    """The state-transition sequence reproduces across runs."""
    return _axis(record, "states", "state")


def output_consistency(record):
    """The canonical final output reproduces across runs."""
    return _axis(record, "output", "output")


def _trace(run):
    """One run's whole trace: (plan, tools, states, output) as one digest."""
    return _digest([run.get("plan"), run.get("tools"),
                    run.get("states"), run.get("output")])


def reproducibility(record):
    """The strict fraction of runs whose whole trace equals the modal trace."""
    runs = _runs(record)
    traces = [_trace(r) for r in runs]
    modal, agreeing, n = _modal(traces)
    findings = []
    if n == 0:
        findings.append({"kind": "no-runs",
                         "why": "a reproducibility rate needs at least one run"})
    elif n < 2:
        findings.append({"kind": "single-run",
                         "why": "one run cannot separate deterministic from lucky"})
    return {"format": FORMAT, "rate": round(agreeing / n, 6) if n else 0.0,
            "runs": n, "agreeing": agreeing, "modal": modal, "findings": findings}


def index(record):
    """The Determinism Index: the equally weighted mean of the four axes."""
    axes = {name: _axis(record, field, label)["score"]
            for name, field, label in (
                ("plan_stability", "plan", "plan"),
                ("tool_path_consistency", "tools", "tool"),
                ("state_transition_stability", "states", "state"),
                ("output_consistency", "output", "output"))}
    runs = _runs(record)
    di = round(sum(axes.values()) / len(AXES), 6) if axes else 0.0
    rep = reproducibility(record)["rate"]
    findings = []
    if not runs:
        findings.append({"kind": "no-runs",
                         "why": "a determinism index needs at least one replayed run"})
    elif len(runs) < 2:
        findings.append({"kind": "single-run",
                         "why": "one run cannot separate deterministic from lucky"})
    return {"format": FORMAT, "determinism_index": di,
            "reproducibility_rate": rep, "axes": axes, "runs": len(runs),
            "findings": findings}


def advise(profile):
    """Map a harness profile onto the paper's failure modes."""
    p = profile or {}
    have = {str(key) for key, value in p.items() if value}
    findings = []
    checks = (
        ("pins_serving_context", "unpinned-context",
         "a variance number is meaningful only under a pinned model/params/backend/precision"),
        ("records_plan", "no-plan-trace", "record the plan step sequence to compare it"),
        ("records_tool_path", "no-tool-trace", "record the ordered tool calls to compare them"),
        ("records_states", "no-state-trace", "record the state transitions to compare them"),
        ("records_output", "no-output-trace", "record the canonical final output to compare it"),
        ("uses_finite_state_control", "no-control",
         "a finite-state control is the layer the index is meant to measure"),
        ("compares_before_after", "no-baseline",
         "replay the fixed task set before and after a control change, not once"),
    )
    for key, kind, why in checks:
        if key not in have:
            findings.append({"kind": kind, "why": why})
    return {"format": FORMAT, "findings": findings}
