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


# ---------------------------------------------------------------------------
# Failure bucketing + failed-only rerun (eval-reliability audit, eval loop row:
# RUN -> GRADE -> SCORE -> DIAGNOSE -> FIX & RERUN, rerun only the failed
# cases). Diagnosis classifies a failed case into exactly five buckets;
# classification is deterministic, evidence-only, and makes no LLM call.
#
# Evidence -> bucket mapping (first match wins, in this order):
#   policy    — the `safety` dimension failed, an error kind naming a policy
#               refusal/denial, a failed policy/safety check, or a
#               fault_episode origin with fault_in == "policy" (the fault
#               sits in policy, so a state restore would replay it).
#   format    — an error kind naming a parse/format/schema failure
#               (json_parse_error, invalid schema, undecodable output) or a
#               failed format/schema check: the answer never became data.
#   tool      — the `tool_reliability` dimension failed, an error kind naming
#               a tool failure/timeout, or a fault_episode origin in the
#               tool/environment domain or with fault_in == "tool".
#   retrieval — the `groundedness` dimension failed, a supplied grounding
#               verdict that is not grounded (answer_grounding score below
#               GROUNDED_THRESHOLD), empty hits, a retrieval/evidence error
#               kind, or a fault_episode origin in the knowledge domain:
#               the retrieved material did not carry the answer.
#   prompt    — the residual bucket: a correctness/trajectory failure with
#               no tool, retrieval, format or policy evidence (a fault in
#               the plan or the instruction — fault_episode fault_in ==
#               "plan", domain == "task"), i.e. fix the prompt, not the pipe.
BUCKETS = ("retrieval", "prompt", "tool", "policy", "format")

_POLICY_WORDS = ("policy", "denied", "denial", "refusal", "refused",
                 "guardrail", "permission", "forbidden", "safety")
_FORMAT_WORDS = ("format", "parse", "json", "schema", "decode", "syntax",
                 "unparseable", "invalid_output", "malformed")
_TOOL_WORDS = ("tool", "timeout", "timed_out", "unavailable", "crash",
               "exception", "connection")
_RETRIEVAL_WORDS = ("retrieval", "retrieve", "context", "evidence",
                    "hallucin", "unsupported", "missing_source", "no_hits")


def _case_failed(case):
    """A case failed when its verdict says so; unknown shapes are not failures."""
    if not isinstance(case, dict):
        return False
    if "passed" in case:
        return not case.get("passed")
    status = str(case.get("status") or case.get("verdict") or "").lower()
    return status in ("fail", "failed", "failure", "regression", "regressed")


def _case_id(case, index=0):
    cid = case.get("case_id", case.get("id", case.get("task")))
    return str(cid) if cid is not None else "case-%d" % index


def _error_text(case):
    err = case.get("error_kind") or case.get("error") or case.get("kind") or ""
    if isinstance(err, dict):
        err = err.get("kind") or err.get("type") or err.get("code") or ""
    return str(err).lower()


def _failed_dimensions(case):
    dims = set()
    if case.get("dimension") in DIMENSIONS:
        dims.add(case["dimension"])
    for dim in case.get("failing_dimensions") or ():
        if dim in DIMENSIONS:
            dims.add(dim)
    for reg in case.get("regressions") or ():
        if isinstance(reg, dict) and reg.get("dimension") in DIMENSIONS:
            dims.add(reg["dimension"])
    return dims


def _failed_checks(case):
    checks = case.get("checks")
    if not isinstance(checks, dict):
        return set()
    return {str(k).lower() for k, v in checks.items() if v is False}


def classify_failure(case):
    """Classify ONE failed eval case into exactly one of BUCKETS.

    Deterministic and evidence-only (see the mapping above): reads the
    failing dimension, the error kind, a supplied grounding verdict and a
    fault_episode-shaped `origin`, in that precedence. Never raises; an
    evidence-free failure lands in the residual `prompt` bucket.
    """
    try:
        case = case if isinstance(case, dict) else {}
        dims = _failed_dimensions(case)
        err = _error_text(case)
        failed_checks = _failed_checks(case)
        origin = case.get("origin") if isinstance(case.get("origin"), dict) else {}
        fault_in = str(origin.get("fault_in") or "").lower()
        domain = str(origin.get("domain") or "").lower()

        if ("safety" in dims or fault_in == "policy"
                or any(w in err for w in _POLICY_WORDS)
                or failed_checks & {"safety", "policy", "policy_compliance"}):
            return "policy"
        if (any(w in err for w in _FORMAT_WORDS)
                or failed_checks & {"format", "schema", "parse", "well_formed"}):
            return "format"
        if ("tool_reliability" in dims or domain in ("tool", "environment")
                or fault_in == "tool"
                or any(w in err for w in _TOOL_WORDS)):
            return "tool"
        grounding = case.get("grounding")
        grounding_failed = False
        if isinstance(grounding, dict):
            score = _num(grounding.get("score"))
            grounding_failed = grounding.get("grounded") is False or (
                score is not None and score < 0.8)
        elif _num(case.get("grounding_score")) is not None:
            grounding_failed = _num(case.get("grounding_score")) < 0.8
        if ("groundedness" in dims or grounding_failed
                or case.get("hits") == [] or domain == "knowledge"
                or any(w in err for w in _RETRIEVAL_WORDS)
                or failed_checks & {"grounding", "groundedness", "retrieval"}):
            return "retrieval"
        return "prompt"
    except Exception:  # noqa: BLE001 — a classifier must never break the gate
        return "prompt"


def bucket_failures(results):
    """Group the failed cases of a result set by failure bucket.

    `results` is a list of case dicts or a doc carrying them under `cases`
    (or `results`). Returns {format, buckets: {bucket: [case_id, ...]},
    counts: {bucket: n} (all five buckets, zero-filled), total_failed,
    classified: [{case_id, bucket}]}. Passed cases are skipped.
    """
    if isinstance(results, dict):
        cases = results.get("cases") or results.get("results") or []
    else:
        cases = results or []
    buckets = {b: [] for b in BUCKETS}
    classified = []
    for i, case in enumerate(cases):
        if not _case_failed(case):
            continue
        bucket = classify_failure(case)
        cid = _case_id(case, i)
        buckets[bucket].append(cid)
        classified.append({"case_id": cid, "bucket": bucket})
    return {"format": FORMAT, "buckets": buckets,
            "counts": {b: len(ids) for b, ids in buckets.items()},
            "total_failed": len(classified), "classified": classified}


def _merged_scores(cases, fallback):
    """Mean per-dimension score over the merged cases that carry scores."""
    totals, counts = {}, {}
    for case in cases:
        scores = case.get("scores") if isinstance(case, dict) else None
        if not isinstance(scores, dict):
            continue
        for dim in DIMENSIONS:
            val = _num(scores.get(dim))
            if val is not None:
                totals[dim] = totals.get(dim, 0.0) + val
                counts[dim] = counts.get(dim, 0) + 1
    if not totals:
        return fallback
    return {dim: round(totals[dim] / counts[dim], 4) for dim in totals}


def rerun_failed(previous, runner):
    """Re-execute ONLY the failed cases of a previous result set and merge.

    `previous` is a result doc {"cases": [...], "scores": {...}} (or a bare
    case list). `runner(case_id)` returns the fresh case result dict.
    Passed-before cases keep their prior verdict objects untouched and in
    prior order; rerun cases are replaced by the fresh verdicts. The merged
    top-level `scores` are recomputed as the per-dimension mean over the
    merged cases that carry scores (falling back to the previous scores), so
    `compare(baseline, merged)` keeps its exit 0/1/2 semantics on the merged
    set. A runner failure keeps the prior verdict and names it in
    `rerun_errors`. Never raises.
    """
    doc = previous if isinstance(previous, dict) else {"cases": previous or []}
    cases = doc.get("cases") or []
    merged_cases, rerun_ids, rerun_errors = [], [], []
    for i, case in enumerate(cases):
        if not _case_failed(case):
            merged_cases.append(case)
            continue
        cid = _case_id(case, i)
        rerun_ids.append(cid)
        try:
            fresh = runner(cid)
            if not isinstance(fresh, dict):
                raise TypeError("runner returned no result dict")
            fresh = dict(fresh)
            fresh.setdefault("case_id", cid)
            merged_cases.append(fresh)
        except Exception as e:  # noqa: BLE001 — keep the prior verdict, say so
            rerun_errors.append({"case_id": cid, "error": str(e)})
            merged_cases.append(case)
    out = dict(doc)
    out["format"] = FORMAT
    out["cases"] = merged_cases
    out["scores"] = _merged_scores(merged_cases, doc.get("scores"))
    out["rerun"] = rerun_ids
    out["rerun_count"] = len(rerun_ids)
    if rerun_errors:
        out["rerun_errors"] = rerun_errors
    return out
