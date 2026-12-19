#!/usr/bin/env python3
"""Pre-ship gate — a deterministic verdict over pre-ship evidence. Pure.

WHY: an LLM review (`evolve.review`) is advice, not a gate: it cannot block,
its author can be its reviewer, and a red step can be talked past. Frontier
practice is the opposite shape — deterministic gates the agent cannot skip
or edit away, evidence attached (command + outcome), reviewer != author, a
retry cap with escalation, and checks on the DIFF, not only on the build.

This module is the VERDICT half, deliberately dumb and pure:

  * `evaluate(record)` — record = {author, attempt, max_attempts, head,
    runtime_changed, steps: [{name, status, required}], review:
    {reviewer, verdict, head} | None, not_exercised: [...]}.
    verdict `pass` only when EVERY required step passed, the health step
    passed when runtime code changed (post-restart proof is owed then),
    an INDEPENDENT reviewer passed THIS head, and the attempt is inside
    the cap. Anything else is `block` with named reasons; past the cap the
    block carries `escalate: True` (stop retrying, hand to a human).
  * A missing required step blocks exactly like a red one — a gate that
    treats "not run" as "passed" is a gate that can be skipped.
  * `not_exercised` is carried through verbatim: what was NOT proven is
    part of the verdict, never hidden by a green headline.

The EXECUTION half (running git/tests/scanners, writing the evidence file)
is `scripts/preship_gate.py` — this checker never runs or writes anything,
per this package's contract. Never raises.
"""
from __future__ import annotations

FORMAT = "longrun-preship-gate/1"

_PASS = ("pass", "passed", "ok")


def _text(v):
    try:
        return str(v or "").strip()
    except Exception:
        return ""


def _status(step):
    return _text(step.get("status")).lower() if isinstance(step, dict) else ""


def evaluate(record):
    """Verdict over one pre-ship evidence record. Pure; never raises."""
    rec = record if isinstance(record, dict) else {}
    reasons = []
    try:
        steps = [s for s in (rec.get("steps") or []) if isinstance(s, dict)]
    except Exception:
        steps = []
    by_name = {}
    for s in steps:
        name = _text(s.get("name"))
        if not name:
            continue
        # 2026-12-19 (evolve.review finding, verified): a DUPLICATE step name
        # silently overwrote the earlier entry, so a later "pass" could mask
        # a failed required step in a hand-crafted record. The WORST status
        # wins: pass(2) > skip(1) > anything else(0).
        prev = by_name.get(name)
        if prev is None:
            by_name[name] = s
            continue

        def _rank(st):
            v = _status(st)
            return 2 if v in _PASS else (1 if v in ("skip", "skipped") else 0)

        if _rank(s) < _rank(prev):
            by_name[name] = s
    # Required steps: flagged on the step, or named in `required_steps`.
    # Two are required by the GATE ITSELF on any codebase — scope (what is
    # shipping?) and secret_scan (what must never ship?) — so deleting the
    # step from the record cannot skip them.
    required = {"scope", "secret_scan"}
    required |= {_text(s.get("name")) for s in steps
                 if s.get("required") is True and _text(s.get("name"))}
    try:
        required |= {_text(n) for n in (rec.get("required_steps") or []) if _text(n)}
    except Exception:  # noqa: BLE001 — a malformed list adds nothing, never raises
        pass
    for name in sorted(required):
        step = by_name.get(name)
        if step is None:
            reasons.append("required step %r was not run" % name)
        elif _status(step) not in _PASS:
            reasons.append("required step %r did not pass (status=%s)"
                           % (name, _status(step) or "?"))
    # Health: runtime code changed => a post-restart health proof is a
    # required step whatever its flag says (a skip is a debt, not a pass).
    if rec.get("runtime_changed") is True:
        health = by_name.get("health")
        if health is None or _status(health) not in _PASS:
            reasons.append("runtime code changed but health did not pass "
                           "after a restart (post-restart proof owed)")
    # Independent review of THIS head.
    review = rec.get("review") if isinstance(rec.get("review"), dict) else None
    author = _text(rec.get("author"))
    if review is None:
        reasons.append("no independent review evidence recorded")
    else:
        reviewer = _text(review.get("reviewer"))
        if not reviewer:
            reasons.append("review evidence names no reviewer")
        elif not author:
            # 2026-12-19 (evolve.review finding, verified): an EMPTY author
            # let reviewer==author pass vacuously — independence must be
            # POSITIVELY established, never defaulted.
            reasons.append("record names no author — review independence "
                           "cannot be established")
        elif reviewer.lower() == author.lower():
            reasons.append("reviewer %r is the author — review must be "
                           "independent" % reviewer)
        if _text(review.get("verdict")).lower() not in _PASS:
            reasons.append("review verdict is not pass (verdict=%s)"
                           % (_text(review.get("verdict")) or "?"))
        head, rhead = _text(rec.get("head")), _text(review.get("head"))
        if not head or not rhead:
            # 2026-12-19 (evolve.review finding, verified): a review that
            # does not NAME its head passed as a review of any head — the
            # head-binding is positive, like the stale-head block below.
            reasons.append("review is not bound to the shipping head "
                           "(record head=%s, review head=%s)"
                           % (head or "?", rhead or "?"))
        elif head != rhead:
            reasons.append("review covers head %s, not the shipping head %s"
                           % (rhead, head))
    # Retry cap: past it, retrying is thrash — escalate instead.
    try:
        attempt = int(rec.get("attempt") or 1)
    except (TypeError, ValueError):
        attempt = 1
    try:
        cap = int(rec.get("max_attempts") or 3)
    except (TypeError, ValueError):
        cap = 3
    cap = max(1, cap)
    escalate = attempt > cap
    if escalate:
        reasons.append("attempt %d exceeds the retry cap %d — escalate, "
                       "do not retry" % (attempt, cap))
    try:
        not_ex = [_text(x) for x in (rec.get("not_exercised") or []) if _text(x)]
    except Exception:
        not_ex = []
    blocked = bool(reasons)
    return {"format": FORMAT, "verdict": "block" if blocked else "pass",
            "blocked": blocked, "escalate": escalate,
            "reasons": reasons, "not_exercised": not_ex,
            "attempt": attempt, "max_attempts": cap}
