#!/usr/bin/env python3
"""Prefix score — read an early prefix and warn BEFORE the turn ends badly.

Source: arXiv:2609.31995 (CER). A prefix-based prediction of the terminal reward
gives +4.2 pp RM@8, reaches parity with 15.3% of the tokens, and in RL saves
52.7% of policy-and-judge tokens. The expensive failure it attacks is a long,
coherent trajectory built on an EARLY WRONG HYPOTHESIS: by the time the model
notices, the whole run has been paid for. A prefix predictor sees the shape of
the failure while it is still cheap to change course.

Longrun already has three stopping aids, none of which reads the PREFIX:
  * `plan/keepgoing.decide` — open nodes / stale rounds / a wall-clock cap;
  * `plan/difficulty.score` — allocates best-of-N and continuation ROUNDS (how
                              much budget to GRANT), never a stop;
  * `agent._stuck_note`     — reacts to ONE repeated or failing CALL.
What is missing is the paper's signal: a deterministic score over the signals the
loop already carries (how many DIFFERENT ways the turn has failed, whether
anything has succeeded, how long the prefix is) that predicts a bad ending and
turns it into ONE re-plan directive — then an honest hand-back at a higher bar.
A wrong stop is worse than a slow turn, so the bars default generous and the
hand-back always names what is unfinished.

Pure: cards in, a score and an advice out. No model, no clock, no state.
"""
from __future__ import annotations

FORMAT = "longrun-prefix-score/1"

DEFAULTS = {
    "enabled": True,
    #: Below this many tool calls the prefix is NOISE, not a hypothesis: a short
    #: prefix that failed once must never trigger a re-plan.
    "min_steps": 6,
    #: Score at which the harness issues ONE re-plan directive.
    "replan_at": 0.60,
    #: Score at which it asks for an honest hand-back (deliver + name the gap).
    "handback_at": 0.85,
    #: The prefix length at which the "long run already paid" term saturates.
    "step_budget": 15,
}


def _signature(card):
    """A failure SIGNATURE: the tool plus the first non-empty line of its output.

    Two DIFFERENT failures of one tool are two signatures; the same failure twice
    is one. The count of DISTINCT signatures is what separates "stuck on one
    contract" (a per-call nudge handles it) from "a trajectory failing in many
    ways" (the prefix the paper says to abandon early).
    """
    tool = str((card or {}).get("tool") or "")
    out = str((card or {}).get("output") or "")
    line = ""
    for raw in out.splitlines():
        raw = raw.strip()
        if raw:
            line = raw
            break
    return "%s|%s" % (tool, line[:80])


def score(cards, c=None):
    """A deterministic bad-ending score in [0,1] from the turn's own tool cards.

    `cards` is `agent._turn_trace` shape: `{"tool","args","ok","output","exit_code"}`.
    """
    c = c or DEFAULTS
    rows = [x for x in (cards or []) if isinstance(x, dict)]
    steps = len(rows)
    fails = [x for x in rows if x.get("ok") is False]
    oks = [x for x in rows if x.get("ok") is True]
    sigs = {_signature(x) for x in fails}
    tail = 0
    for x in reversed(rows):
        if x.get("ok") is False:
            tail += 1
        else:
            break
    out = {"format": FORMAT, "steps": steps, "failures": len(fails),
           "distinct_failures": len(sigs), "successes": len(oks),
           "tail_failures": tail}
    if not c.get("enabled", True):
        out.update({"score": 0.0, "advice": "continue", "why": "disabled"})
        return out
    if steps < int(c.get("min_steps") or 0):
        out.update({"score": 0.0, "advice": "continue", "why": "prefix-too-short"})
        return out
    total = 0.0
    # many DIFFERENT failures = an early wrong hypothesis, and expensive
    total += 0.40 * min(len(sigs) / 3.0, 1.0)
    # nothing has worked yet
    if not oks:
        total += 0.10
    # failing NOW, in a row
    total += 0.25 * min(tail / 4.0, 1.0)
    # a long prefix already paid for
    total += 0.25 * min(steps / float(c.get("step_budget") or 15), 1.0)
    sc = round(max(0.0, min(1.0, total)), 3)
    advice = ("handback" if sc >= float(c.get("handback_at") or 0.85)
              else "replan" if sc >= float(c.get("replan_at") or 0.60)
              else "continue")
    out.update({"score": sc, "advice": advice})
    return out


def note(record):
    """The one directive for a re-plan / hand-back advice, or "" for "continue"."""
    advice = str((record or {}).get("advice") or "continue")
    if advice == "replan":
        return ("PREFIX CHECK (harness): %s call(s), %s different failure(s), "
                "%s verified success(es). The approach may rest on an early wrong "
                "hypothesis. Re-plan ONCE from what you already know — change the "
                "premise or the method, not the wording — then resume; do NOT "
                "repeat a call that has already failed."
                % (record.get("steps"), record.get("distinct_failures"),
                   record.get("successes")))
    if advice == "handback":
        return ("PREFIX CHECK (harness): %s call(s) and %s different failure(s) "
                "with %s verified success(es) — this prefix is past cheap. Do not "
                "start another exploratory call. Deliver what you have NOW, and in "
                "ONE line name the step that is still unfinished and what stopped "
                "it, so the operator can decide."
                % (record.get("steps"), record.get("distinct_failures"),
                   record.get("successes")))
    return ""


def should(record, stage=0):
    """The next stage to issue: 0 = none, 1 = re-plan, 2 = hand-back.

    `stage` is the caller's own per-turn progress (0 none, 1 re-plan issued,
    2 hand-back issued), so a turn gets at most ONE re-plan and then at most ONE
    hand-back — never a stream of warnings.
    """
    advice = str((record or {}).get("advice") or "continue")
    try:
        stage = int(stage or 0)
    except (TypeError, ValueError):
        stage = 0
    if advice == "handback":
        return 2 if stage < 2 else 0
    if advice == "replan" and stage < 1:
        return 1
    return 0
