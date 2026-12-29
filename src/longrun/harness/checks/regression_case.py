#!/usr/bin/env python3
"""Regression case — freeze a FAILED trace into a replayable case (never a passing one).

Sources: agent-observability methodology (freeze failed traces into replayable
regression cases, so a defect can never silently return); Harness AgentTrace
(2026): an eval harness diffed not the final answer alone but the whole
trajectory, because the same score hides a changed path; OpenAI/Anthropic evals
guidance to turn every production failure into a permanent case. Checked
2026-12-29.

Longrun buckets eval failures (`harness/checks/eval_failures.py`) and reruns the
failed subset, but nothing turns ONE observed failure into a frozen, replayable
case: the artifact CI can re-run forever. This module is that loop, report-only.

  * `freeze(run)` — a failed run in, a replayable regression case out (a PASSING
    run freezes to nothing: a regression case is born only from a failure).
  * `replay(case, observed)` — a fresh run against a frozen case:
    `pass` (no longer reproduces), `regress` (same failure), `changed` (a
    DIFFERENT failure — the old case no longer pins what it pinned).
  * `suite(cases)` — the aggregate verdict over many cases.
  * `advise(profile)` — map a harness profile onto the loop it lacks.

Pure: plain dicts in, a verdict out. No clock, no runner, no network — the caller
supplies the observed runs, so the verdict is reproducible from a transcript.
"""
from __future__ import annotations

FORMAT = "longrun-regression-case/1"
FAIL_STATUSES = ("fail", "failed", "failure", "error", "error_", "regressed", "regression")
PASS_STATUSES = ("pass", "passed", "ok", "success", "succeeded")


def _status(run):
    if not isinstance(run, dict):
        return ""
    return str(run.get("status") or run.get("verdict") or "").strip().lower()


def _failed(run):
    """A run failed when its status says so; an unknown shape is not a failure."""
    st = _status(run)
    if st in PASS_STATUSES:
        return False
    if st in FAIL_STATUSES:
        return True
    if isinstance(run, dict) and "passed" in run:
        return not bool(run["passed"])
    return False


def _steps(run):
    if not isinstance(run, dict):
        return []
    raw = run.get("steps") or run.get("trajectory") or []
    return [s for s in raw if isinstance(s, dict)]


def _step_failed(step):
    st = str(step.get("status") or step.get("verdict") or "").lower()
    return bool(step.get("error") or step.get("failed") or st in FAIL_STATUSES)


def _error_kind(step):
    err = step.get("error") if isinstance(step, dict) else None
    if isinstance(err, dict):
        err = err.get("kind") or err.get("type") or err.get("code")
    kind = step.get("error_kind") if isinstance(step, dict) else None
    return str(kind or err or "").lower().strip()


def _first_failing_step(steps):
    for i, s in enumerate(steps):
        if _step_failed(s):
            return i, s
    return (len(steps) - 1, steps[-1]) if steps else (None, None)


def _signature(run):
    """A stable fingerprint of a failure: the failing step's tool + error kind."""
    steps = _steps(run)
    idx, step = _first_failing_step(steps)
    if step is None:
        return {"step": None, "tool": None, "error_kind": ""}
    tool = step.get("tool") or step.get("name") or step.get("action")
    return {"step": idx, "tool": str(tool) if tool is not None else None,
            "error_kind": _error_kind(step)}


def freeze(run):
    """A failed run in, a replayable regression case out. Never raises.

    A PASSING run is not a regression: it freezes to `not-a-failure` with no
    case (the one thing a regression suite must not do is pin success). A failed
    run keeps its goal, the step sequence up to and including the failing step,
    the expected outcome, and the failure signature CI compares against.
    """
    if not _failed(run):
        return {"format": FORMAT, "verdict": "not-a-failure",
                "why": "only a failure may become a regression case",
                "case": None}
    run = run if isinstance(run, dict) else {}
    steps = _steps(run)
    idx, _ = _first_failing_step(steps)
    replay_steps = steps if idx is None else steps[:idx + 1]
    sig = _signature(run)
    case_id = str(run.get("id") or run.get("case_id")
                  or "%s::%s" % (sig.get("tool") or "run", sig.get("error_kind") or "fail"))
    case = {
        "case_id": case_id,
        "goal": run.get("goal") or run.get("task") or run.get("input"),
        "replay_steps": replay_steps,
        "step_count": len(replay_steps),
        "expected": run.get("expected") if run.get("expected") is not None
                    else {"status": "pass"},
        "signature": sig,
    }
    return {"format": FORMAT, "verdict": "frozen", "case": case}


def replay(case, observed):
    """A fresh run against a frozen case. Never raises.

    `pass` — the defect no longer reproduces (the case's value is now a guard);
    `regress` — the SAME failure signature returned; `changed` — a failure
    returned but with a DIFFERENT signature, so the old case no longer pins what
    it pinned (a new case is owed, the old one is stale).
    """
    case = case if isinstance(case, dict) else {}
    want = case.get("signature") if isinstance(case.get("signature"), dict) else {}
    if not _failed(observed):
        return {"format": FORMAT, "case_id": case.get("case_id"),
                "verdict": "pass", "expected_kind": want.get("error_kind")}
    got = _signature(observed if isinstance(observed, dict) else {})
    same_kind = (want.get("error_kind") or "") == (got.get("error_kind") or "")
    same_step = want.get("tool") == got.get("tool")
    if same_kind and same_step:
        verdict = "regress"
    elif same_kind:
        verdict = "regress"
    else:
        verdict = "changed"
    return {"format": FORMAT, "case_id": case.get("case_id"), "verdict": verdict,
            "expected_kind": want.get("error_kind"), "observed_kind": got.get("error_kind"),
            "expected_tool": want.get("tool"), "observed_tool": got.get("tool")}


def suite(cases):
    """The aggregate over many frozen cases: does the regression suite hold?

    A suite `regressed` the moment any case still regresses; a `changed` case is
    a signal to re-freeze (the suite has a stale pin), not a green.
    """
    rows = [c for c in (cases or []) if isinstance(c, dict)]
    counts = {"pass": 0, "regress": 0, "changed": 0}
    regressed, changed = [], []
    for r in rows:
        v = str(r.get("verdict") or "").lower()
        if v in counts:
            counts[v] += 1
        cid = r.get("case_id")
        if v == "regress":
            regressed.append(cid)
        elif v == "changed":
            changed.append(cid)
    findings = []
    if not rows:
        findings.append({"kind": "no-cases",
                         "why": "a regression suite with no frozen failures proves nothing"})
    if regressed:
        findings.append({"kind": "regressed",
                         "why": "%d frozen failure(s) still reproduce" % len(regressed),
                         "cases": regressed})
    if changed:
        findings.append({"kind": "stale-pin",
                         "why": "%d case(s) now fail differently: re-freeze them" % len(changed),
                         "cases": changed})
    if not rows:
        verdict = "empty"
    elif regressed:
        verdict = "regressed"
    elif changed:
        verdict = "stale"
    else:
        verdict = "held"
    return {"format": FORMAT, "total": len(rows), "counts": counts,
            "verdict": verdict, "findings": findings}


def advise(profile):
    """Map a harness profile onto the failure-to-regression loop it lacks."""
    have = {str(k) for k, v in (profile or {}).items() if v}
    checks = (
        ("captures_trajectories", "no-trace-capture",
         "capture the full trajectory (steps + observations), not the final answer alone"),
        ("freezes_failures", "no-freeze",
         "turn every observed failure into a frozen, replayable case"),
        ("replays_in_ci", "no-replay-gate",
         "re-run frozen cases on the deterministic gate so a defect cannot return"),
        ("compares_signature", "no-signature",
         "compare the failure signature, not just pass/fail: a changed failure is a stale pin"),
        ("never_freezes_pass", "pins-success",
         "never freeze a passing run as a regression case"),
        ("refreshes_stale", "no-refresh",
         "re-freeze a case whose failure signature has changed"),
    )
    findings = [{"kind": kind, "why": why}
                for key, kind, why in checks if key not in have]
    return {"format": FORMAT, "findings": findings}
