#!/usr/bin/env python3
"""Outcomes — rubric-graded done-ness with a separate grader loop. Pure.

Source: Dec-2026 frontier (researched 2026-12-11/13):

- Anthropic Claude Managed Agents "Outcomes" (public beta May 2026): the
  developer writes a rubric describing what success looks like; a SEPARATE
  grader evaluates the artifact and returns gaps to the working agent until
  the criteria are satisfied, the iteration budget is reached, or the outcome
  fails. Managed evaluator-optimizer loop with observable lifecycle events;
  integrates with webhooks so a caller can fire-and-forget without polling
  (claude.com/blog/new-in-claude-managed-agents; developersdigest.tech).
- Operator guidance: evaluator-optimizer works best when evaluation criteria
  are clear and iterative refinement provides measurable value.

Longrun gap: `plan/turn_verify.py` bounces an incomplete close, `judge.py`
scores, `checks/rubric_verification.py` audits a verifier — but no explicit
Outcome object (rubric + revision budget + grader verdict + webhook event)
the operator or API caller can attach to a deliverable. This module is that
deterministic record:

- `define_outcome(name, criteria, max_iters)` — the rubric.
- `grade(outcome, judgments, attempt)` — grader verdict per criterion plus
  the loop decision: `pass` (all met) / `revise` (gaps remain, budget left)
  / `fail` (budget exhausted with gaps).
- `webhook_payload(outcome_id, verdict, gaps)` — the fire-and-forget event.

Pure: dicts in, new dicts out. Never raises.
"""
from __future__ import annotations

FORMAT = "longrun-outcome/1"

VERDICTS = ("pass", "revise", "fail")


def _text(value):
    try:
        return str(value or "").strip()
    except Exception:
        return ""


def define_outcome(name, criteria, max_iters=3):
    """Build an Outcome rubric record. Pure."""
    try:
        budget = int(max_iters)
    except (TypeError, ValueError):
        budget = 3
    if budget < 1:
        budget = 1
    if budget > 10:
        budget = 10
    norm = []
    seen = set()
    try:
        rows = list(criteria or [])
    except Exception:
        rows = []
    for i, crit in enumerate(rows):
        if isinstance(crit, str):
            cid, text = "C%d" % (i + 1), crit
        elif isinstance(crit, dict):
            cid = _text(crit.get("id")) or ("C%d" % (i + 1))
            text = _text(crit.get("text") or crit.get("criterion"))
        else:
            continue
        if not text or cid in seen:
            continue
        seen.add(cid)
        norm.append({"id": cid, "text": text})
    return {"format": FORMAT, "name": _text(name) or "outcome",
            "criteria": norm, "max_iters": budget}


def grade(outcome, judgments, attempt=1):
    """Grade one artifact against the rubric. Pure.

    `judgments` maps criterion id -> {"met": bool, "gap": str}.
    A missing judgment is UNMET (the dangerous error is over-acceptance:
    never credit a criterion nobody checked).
    """
    outcome = outcome if isinstance(outcome, dict) else {}
    try:
        criteria = list(outcome.get("criteria") or [])
    except Exception:
        criteria = []
    try:
        raw_budget = outcome.get("max_iters"); budget = int(3 if raw_budget is None else raw_budget)
    except (TypeError, ValueError):
        budget = 3
    budget = max(1, min(10, budget))
    try:
        attempt_n = int(attempt)
    except (TypeError, ValueError):
        attempt_n = 1
    if attempt_n < 1:
        attempt_n = 1
    judgments = judgments if isinstance(judgments, dict) else {}
    rows = []
    for crit in criteria:
        if not isinstance(crit, dict):
            continue
        cid = _text(crit.get("id"))
        judge = judgments.get(cid)
        met = bool(isinstance(judge, dict) and judge.get("met") is True)
        judge = judge if isinstance(judge, dict) else {}
        gap = "" if met else _text(judge.get("gap") or "no passing evidence")
        rows.append({"id": cid, "met": met, "gap": gap})
    gaps = [r for r in rows if not r["met"]]
    if not rows:
        verdict = "fail"
    elif not gaps:
        verdict = "pass"
    elif attempt_n >= budget:
        verdict = "fail"
    else:
        verdict = "revise"
    return {"format": FORMAT, "verdict": verdict, "rows": rows,
            "gaps": gaps, "attempt": attempt_n, "max_iters": budget,
            "met": len(rows) - len(gaps), "total": len(rows)}


def webhook_payload(outcome_id, verdict, gaps=None):
    """Fire-and-forget completion event for an Outcome. Pure."""
    vel = _text(verdict).lower()
    if vel not in VERDICTS:
        vel = "fail"
    try:
        gap_rows = [dict(g) for g in (gaps or []) if isinstance(g, dict)]
    except Exception:
        gap_rows = []
    return {"format": FORMAT, "event": "outcome.%s" % vel,
            "outcome_id": _text(outcome_id) or "outcome",
            "verdict": vel, "gaps": gap_rows}
