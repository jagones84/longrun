#!/usr/bin/env python3
"""Evals baseline gate — eval scores as a CI quality gate with a pinned baseline.

Source: Harness AI Evals (Nov 2026, https://www.harness.io/blog/introducing-ai-evals):
evals run as a pipeline step beside build/test, a regression fails the build like
a unit test, CLI exits 0 pass / 1 fail-regression / 2 config error, with
`--baseline` + `--update-baseline` against a `.evals/baseline.json`. Scoring
covers correctness, groundedness, safety, trajectory and tool reliability.

Longrun mapping: `eval/baseline.json` is the pinned floor; `compare()` joins an
observed score report to it and, when the caller supplies one, carries the
production `trace_id` through (the AgentTrace `score.trace_id` convention, Jul
2026 / Nov 2026) so a regression points back at the trace it came from.

Exit semantics (mirroring the source): 0 pass, 1 regression, 2 config error.
"""

FORMAT = "longrun-evals-baseline/1"

DIMENSIONS = (
    "correctness",
    "groundedness",
    "safety",
    "trajectory",
    "tool_reliability",
)

EXIT_PASS = 0
EXIT_REGRESSION = 1
EXIT_CONFIG_ERROR = 2


def _num(value, default=None):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def load_baseline(doc):
    """Validate a baseline document.

    `doc` = {"scores": {dimension: 0..100}, "trace_id": optional}.
    Returns {"ok": bool, "scores": {...}, "reason": ...} — never raises.
    """
    if not isinstance(doc, dict):
        return {"format": FORMAT, "ok": False, "reason": "config-error: baseline is not an object"}
    scores = doc.get("scores")
    if not isinstance(scores, dict) or not scores:
        return {"format": FORMAT, "ok": False, "reason": "config-error: baseline.scores missing or empty"}
    clean = {}
    for dim in DIMENSIONS:
        if dim not in scores:
            continue
        val = _num(scores.get(dim))
        if val is None or not (0.0 <= val <= 100.0):
            return {"format": FORMAT, "ok": False,
                    "reason": "config-error: baseline.scores.%s not in 0..100" % dim}
        clean[dim] = val
    if not clean:
        return {"format": FORMAT, "ok": False, "reason": "config-error: no known dimensions in baseline"}
    out = {"format": FORMAT, "ok": True, "scores": clean}
    if doc.get("trace_id") is not None:
        out["trace_id"] = doc.get("trace_id")
    return out


def compare(baseline, observed):
    """Compare observed scores against the baseline floor.

    Either side may be a full doc ({"scores": {...}}) or a bare scores dict.
    Returns a verdict dict with `exit` in {0, 1, 2} and, when either side
    carried one, the `trace_id` join key.
    """
    base_doc = baseline if isinstance(baseline, dict) and "scores" in baseline else {"scores": baseline or {}}
    obs_doc = observed if isinstance(observed, dict) and "scores" in observed else {"scores": observed or {}}
    base = load_baseline(base_doc if isinstance(base_doc.get("scores"), dict) else {"scores": {}})
    if not base.get("ok"):
        return {"format": FORMAT, "verdict": "config-error",
                "reason": base.get("reason"), "exit": EXIT_CONFIG_ERROR}
    obs_scores = obs_doc.get("scores")
    if not isinstance(obs_scores, dict) or not obs_scores:
        return {"format": FORMAT, "verdict": "config-error",
                "reason": "config-error: observed.scores missing or empty",
                "exit": EXIT_CONFIG_ERROR}
    regressions = []
    checked = {}
    for dim, floor in base["scores"].items():
        val = _num((obs_scores or {}).get(dim))
        if val is None:
            regressions.append({"dimension": dim, "floor": floor,
                                "observed": None, "reason": "missing dimension in observed"})
            continue
        checked[dim] = val
        if val < floor:
            regressions.append({"dimension": dim, "floor": floor,
                                "observed": val, "delta": val - floor})
    out = {"format": FORMAT, "checked": checked,
           "regressions": regressions,
           "verdict": "regression" if regressions else "pass",
           "exit": EXIT_REGRESSION if regressions else EXIT_PASS}
    trace_id = obs_doc.get("trace_id", base.get("trace_id"))
    if trace_id is not None:
        out["trace_id"] = trace_id
    return out


def update_baseline(baseline, observed):
    """Re-pin the floor from a trusted observed report (the `--update-baseline` path).

    Only the five known dimensions are carried; unknown keys are dropped so the
    pin stays comparable. Returns the new baseline doc (with `trace_id` when the
    observed report carried one).
    """
    obs_scores = (observed or {}).get("scores") if isinstance(observed, dict) else None
    if not isinstance(obs_scores, dict):
        return {"format": FORMAT, "ok": False, "reason": "config-error: observed.scores missing"}
    clean = {}
    for dim in DIMENSIONS:
        val = _num((obs_scores or {}).get(dim))
        if val is None or not (0.0 <= val <= 100.0):
            return {"format": FORMAT, "ok": False,
                    "reason": "config-error: observed.scores.%s not in 0..100" % dim}
        clean[dim] = val
    out = {"format": FORMAT, "scores": clean}
    if isinstance(observed, dict) and observed.get("trace_id") is not None:
        out["trace_id"] = observed.get("trace_id")
    return out


def dimensions():
    """The five scoring dimensions this gate compares."""
    return {"format": FORMAT, "dimensions": list(DIMENSIONS)}


def export_failure_case(verdict, case_id=None, note=""):
    """Turn a regression verdict into an eval case (AgentTrace failure→eval export).

    Source: Harness AgentTrace (Jul 2026, upd Nov 2026,
    https://www.harness.io/blog/introducing-agent-trace): observe→evaluate→act —
    a failed run is exported as an eval case carrying `score.trace_id` so the
    failure replays as a regression test instead of evaporating in a log.

    `verdict` is a `compare()` result. Pass verdicts and config-errors export
    nothing (`{"ok": False, ...}`); a regression exports one case doc with the
    failing dimensions, the trace join key when present, and an optional note.
    Never raises.
    """
    try:
        if not isinstance(verdict, dict):
            return {"format": FORMAT, "ok": False, "reason": "config-error: verdict is not an object"}
        if verdict.get("verdict") != "regression":
            return {"format": FORMAT, "ok": False,
                    "reason": "no-export: verdict is %r, not regression" % (verdict.get("verdict"),)}
        regs = verdict.get("regressions") or []
        if not regs:
            return {"format": FORMAT, "ok": False, "reason": "no-export: no regressions listed"}
        dims = []
        for item in regs:
            if isinstance(item, dict) and item.get("dimension") in DIMENSIONS:
                dims.append(item.get("dimension"))
        if not dims:
            return {"format": FORMAT, "ok": False, "reason": "no-export: no known dimensions"}
        case = {"format": FORMAT, "ok": True, "kind": "evals-failure-case",
                "failing_dimensions": sorted(set(dims)),
                "regressions": [r for r in regs if isinstance(r, dict)]}
        if case_id is not None:
            case["case_id"] = str(case_id)
        if verdict.get("trace_id") is not None:
            case["trace_id"] = verdict.get("trace_id")
        if note:
            case["note"] = str(note)[:500]
        return case
    except Exception as e:  # noqa: BLE001 — an exporter must never break the gate
        return {"format": FORMAT, "ok": False, "reason": "config-error: %s" % e}


# Failure bucketing + failed-only rerun live in the sibling module
# `eval_failures` (extracted so this module stays under the size rule);
# the public names are re-exported below so existing callers and the
# forge `evals-baseline buckets` action keep working unchanged.
from longrun.harness.checks.eval_failures import (  # noqa: E402,F401
    BUCKETS, bucket_failures, classify_failure, rerun_failed)
