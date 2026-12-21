#!/usr/bin/env python3
"""Eval failure bucketing + failed-only rerun — the DIAGNOSE/RERUN half.

Extracted from `evals_baseline` (which owns the baseline gate itself) so
each module stays under the repo's size rule; `evals_baseline` imports
and re-exports the public names here (`BUCKETS`, `classify_failure`,
`bucket_failures`, `rerun_failed`), so existing callers — including the
forge `evals-baseline buckets` action — keep working unchanged.

Diagnosis classifies a failed case into exactly five buckets;
classification is deterministic, evidence-only, and makes no LLM call.
The grounding cut-off is `answer_grounding.GROUNDED_THRESHOLD`, imported
from its single owner — never a local literal.
"""
from __future__ import annotations

from longrun.harness.checks import answer_grounding

#: Same format string the baseline gate emits with: these verdicts are
#: part of the evals-baseline report family.
FORMAT = "longrun-evals-baseline/1"


def _num(value, default=None):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _dims():
    """The gate's dimensions, from their single owner (`evals_baseline`).

    Imported lazily: `evals_baseline` imports THIS module at load time to
    re-export its public names, so a top-level import back would cycle.
    """
    from longrun.harness.checks.evals_baseline import DIMENSIONS
    return DIMENSIONS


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
    if case.get("dimension") in _dims():
        dims.add(case["dimension"])
    for dim in case.get("failing_dimensions") or ():
        if dim in _dims():
            dims.add(dim)
    for reg in case.get("regressions") or ():
        if isinstance(reg, dict) and reg.get("dimension") in _dims():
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
                score is not None and score < answer_grounding.GROUNDED_THRESHOLD)
        elif _num(case.get("grounding_score")) is not None:
            grounding_failed = _num(case.get("grounding_score")) < answer_grounding.GROUNDED_THRESHOLD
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
        for dim in _dims():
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
