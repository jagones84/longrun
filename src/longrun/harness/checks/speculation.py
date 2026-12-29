#!/usr/bin/env python3
"""Speculation budget — the observation-stall slack an out-of-order agent can hide.

Source: Yu, Xu, Li et al., *TomasuLLM: Out-of-Order Speculative Execution for
LLM Agents* (arXiv:2609.38201, 2026-09-22, HKUST). Finding: long-running tools
(compilers, test suites, repo commands) dominate coding-agent latency while the
agent idles at every observation boundary — the *observation stall*. The runtime
drafts future actions, runs them in isolated copy-on-write sandboxes, and
commits results **in trajectory order only after validation against committed
state** (1.31x SWE-bench Verified, 1.35x Terminal-Bench 2.0, zero false accepts
across 4,010 audited commit-validation records).

The target ships only an OFF, read-only-prefetch stub (`model/decision.py:249`
`speculative(cfg=None)` → `{"enabled": False, "k": 2, "readonly_only": True}`)
and measures no slack at all. This is the report-only half — a caller-supplied
record of tool calls and speculative results in, a deterministic verdict out:

  * `slack(record)` — the stall latency, and how much of it is draftable ahead.
  * `window(record)` — how many future actions fit in that slack (`k`).
  * `validate(record)` — the commit frontier: a speculative result is published
    only after it matches committed state; a mismatch must be squashed. A
    published mismatch is a `false-accept` — the one failure the paper reports
    as zero.
  * `side_effect(call)` / `may_speculate(call)` — the PASTE/ToolVisor half the
    stub lacks: a call is draftable only when its side effect is declared
    read-only; an UNKNOWN effect fails closed to not-draftable.
  * `predict(history, k)` — the first-order predictor that names WHICH actions
    to draft (TomasuLLM's observation-stall stub ships `k` but predicts nothing).
  * `advise(profile)` — map a harness profile onto the speculation readiness it
    lacks.

Pure: a caller-supplied record in; numbers and a verdict out. No live clock, no
server, no sandbox — the record carries `latency_ms` per call, so the measure is
reproducible from a transcript rather than sampled from the running loop.
"""
from __future__ import annotations

import math

FORMAT = "longrun-speculation/1"
DEFAULT_MIN_SLACK_MS = 200.0


def _calls(record):
    return [c for c in (record or {}).get("calls") or [] if isinstance(c, dict)]


def _specs(record):
    return [s for s in (record or {}).get("speculative") or [] if isinstance(s, dict)]


def _num(value):
    """A finite, non-negative float, or None (bool/str/NaN/inf/negative are not a latency)."""
    if isinstance(value, bool):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) and f >= 0 else None


def slack(record):
    """The observation-stall latency: what the agent idles on, and what is draftable.

    A call contributes to the *stall* when the next action cannot start before
    its observation returns (`blocking`, the default), and to *draftable slack*
    when a future action could have been started before that observation lands
    (`draftable`) — the window TomasuLLM hides behind a copy-on-write draft.
    """
    total = stall = draftable = 0.0
    valid = 0
    for c in _calls(record):
        lat = _num(c.get("latency_ms"))
        if lat is None:
            continue
        valid += 1
        total += lat
        if c.get("blocking", True):
            stall += lat
            if c.get("draftable"):
                draftable += lat
    verdict = "slack-available" if draftable > 0 else "no-slack"
    findings = []
    if not _calls(record) or valid == 0:
        findings.append({"kind": "no-valid-latency",
                         "why": "a slack measure needs at least one call with a finite, non-negative latency_ms"})
        verdict = "insufficient-data"
    elif draftable == 0:
        findings.append({"kind": "no-draftable-slack",
                         "why": "every blocking call serializes the agent: nothing to draft ahead"})
    return {"format": FORMAT, "calls": len(_calls(record)),
            "total_ms": round(total, 3), "stall_ms": round(stall, 3),
            "draftable_ms": round(draftable, 3), "verdict": verdict,
            "findings": findings}


def window(record, min_slack_ms=None):
    """How many future actions fit in the slack: `k = floor(draftable / avg_action)`.

    `min_slack_ms` is the floor below which a plausible draft is not worth a
    sandbox: a slack smaller than one action is reported `too-small`, never
    rounded up to a window of one.
    """
    try:
        floor = float(min_slack_ms if min_slack_ms is not None
                      else (record or {}).get("min_slack_ms"))
    except (TypeError, ValueError):
        floor = DEFAULT_MIN_SLACK_MS
    avg = _num((record or {}).get("avg_action_ms"))
    s = slack(record)
    findings = []
    if avg is None or avg <= 0:
        findings.append({"kind": "no-action-cost",
                         "why": "avg_action_ms is required to size a speculation window"})
        return {"format": FORMAT, "draftable_ms": s["draftable_ms"],
                "avg_action_ms": None, "k": 0, "verdict": "insufficient-data",
                "findings": findings}
    k = int(s["draftable_ms"] // avg)
    if s["draftable_ms"] < floor:
        verdict = "too-small"
        findings.append({"kind": "slack-below-floor",
                         "why": "%.3fms of slack is under the %.3fms floor: a draft pays no sandbox"
                                % (s["draftable_ms"], floor)})
    elif k == 0:
        verdict = "too-small"
        findings.append({"kind": "slack-below-floor",
                         "why": "the slack does not fit one action of %.3fms" % avg})
    else:
        verdict = "window-available"
    return {"format": FORMAT, "draftable_ms": s["draftable_ms"],
            "avg_action_ms": round(avg, 3), "k": max(k, 0), "verdict": verdict,
            "findings": findings}


def validate(record):
    """The commit frontier: only a validated, in-order result may be published.

    Each speculative entry carries `matched` (its result agreed with committed
    state) and `published` (it was surfaced to the model). A validated result is
    `accepted` and published; a mismatch must be `squashed`. A mismatch that was
    still `published` is a **false accept** — the paper's zero-failure guarantee,
    so any false accept makes the frontier `unsafe`.
    """
    specs = _specs(record)
    accepted = squashed = false_accepts = 0
    for s in specs:
        matched = bool(s.get("matched"))
        published = bool(s.get("published"))
        if not matched:
            if published:
                false_accepts += 1
            else:
                squashed += 1
        else:
            accepted += 1
    findings = []
    if not specs:
        findings.append({"kind": "no-speculations",
                         "why": "a commit frontier needs at least one speculative result to judge"})
    if false_accepts:
        findings.append({"kind": "false-accept",
                         "why": "%d speculative result(s) published without a committed match"
                                % false_accepts})
    verdict = "insufficient-data" if not specs else ("unsafe" if false_accepts else "safe")
    return {"format": FORMAT, "speculations": len(specs), "accepted": accepted,
            "squashed": squashed, "false_accepts": false_accepts,
            "verdict": verdict, "findings": findings}


def advise(profile):
    """Map a harness profile onto the speculation readiness it lacks."""
    have = {str(k) for k, v in (profile or {}).items() if v}
    findings = []
    checks = (
        ("records_tool_latency", "no-latency-trace",
         "record per-call latency_ms, or no slack can be measured"),
        ("isolates_drafts", "no-sandbox",
         "a drafted action needs an isolated copy-on-write sandbox to stay safe"),
        ("validates_before_commit", "no-commit-frontier",
         "publish a speculative result only after it matches committed state"),
        ("squashes_mismatch", "no-squash",
         "a mismatch must be discarded, never surfaced: a published mismatch is a false accept"),
        ("readonly_first", "no-readonly-scope",
         "start speculation on read-only tools before mutating ones"),
    )
    for key, kind, why in checks:
        if key not in have:
            findings.append({"kind": kind, "why": why})
    return {"format": FORMAT, "findings": findings}


# --- predictor + side-effect allowlist (PASTE / ToolVisor) --------------------
# The stub above measures slack and names a window `k`; it never names WHICH
# actions to draft nor gates a draft by its side effect. PASTE-style speculative
# tool calling predicts the next calls, runs them ahead in an isolated sandbox,
# and commits only the read-only ones without a world-changing effect; the
# predictor decides WHERE to speculate, the allowlist decides IF the call is safe
# to speculate. Both fail closed.
READONLY_CLASS = "read-only"
#: declared effect strings that ARE draftable without a sandbox.
_READONLY_EFFECTS = ("none", "read", "read-only", "readonly", "pure", "query", "lookup")
_IDEMPOTENT_EFFECTS = ("idempotent", "idempotent-write", "upsert")
_IRREVERSIBLE_EFFECTS = ("irreversible", "delete", "send", "publish", "payment", "destroy")


def _tool_name(call):
    if isinstance(call, dict):
        return str(call.get("tool") or call.get("name") or call.get("action") or "").strip()
    return str(call or "").strip()


def side_effect(call):
    """Classify a call by its side effect. Fail-closed: an unknown effect is
    `unknown` (never assumed read-only).

    Reads `read_only` (bool) and/or a declared `effect` string. Only an EXPLICIT
    read-only declaration yields the draftable `read-only` class; everything else
    — a mutating effect, or no declaration at all — is not draftable without a
    sandbox plus an allowlist entry.
    """
    call = call if isinstance(call, dict) else {}
    if call.get("read_only") is True:
        return READONLY_CLASS
    eff = str(call.get("effect") or "").strip().lower()
    if eff in _READONLY_EFFECTS:
        return READONLY_CLASS
    if eff in _IDEMPOTENT_EFFECTS:
        return "idempotent-write"
    if eff in _IRREVERSIBLE_EFFECTS:
        return "irreversible"
    if call.get("read_only") is False or eff:
        return "mutating"
    return "unknown"


def may_speculate(call, allow=None):
    """Is this call safe to draft ahead? Read-only yes; anything else needs an
    explicit allowlist entry. Fail-closed: `unknown` is never allowed.
    """
    klass = side_effect(call)
    allowed = {READONLY_CLASS} if allow is None else {str(a).strip() for a in allow}
    if klass in allowed:
        return {"format": FORMAT, "allowed": True, "class": klass,
                "reason": "declared %s" % klass}
    if klass == "unknown":
        reason = "no declared effect: an unknown side effect is not draftable"
    else:
        reason = "%s is not on the speculation allowlist" % klass
    return {"format": FORMAT, "allowed": False, "class": klass, "reason": reason}


def predict(history, k=2):
    """Rank the next actions to draft, from a caller-supplied history.

    `history` is the ordered list of tool names (or {tool|name} dicts) already
    called. The predictor is the first-order Markov successor: distinct tools
    ranked by how often they FOLLOWED the last observed tool, tie-broken by first
    occurrence. This is the predictor Longrun's stub lacks — it names `k` but
    predicts nothing.
    """
    seq = [_tool_name(c) for c in (history or [])]
    seq = [s for s in seq if s]
    if len(seq) < 2:
        return {"format": FORMAT, "last": seq[-1] if seq else None,
                "predictions": [], "k": 0, "verdict": "insufficient-history",
                "findings": [{"kind": "no-history",
                              "why": "a predictor needs at least one observed transition"}]}
    last = seq[-1]
    counts, order = {}, {}
    for i in range(len(seq) - 1):
        if seq[i] != last:
            continue
        nxt = seq[i + 1]
        counts[nxt] = counts.get(nxt, 0) + 1
        order.setdefault(nxt, i)
    total = sum(counts.values())
    try:
        top = max(int(k), 0)
    except (TypeError, ValueError):
        top = 0
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], order[kv[0]]))[:top]
    preds = [{"tool": t, "count": n, "confidence": round(n / total, 4)} for t, n in ranked]
    return {"format": FORMAT, "last": last, "predictions": preds, "k": len(preds),
            "verdict": "predictions" if preds else "no-signal",
            "findings": [] if preds else
            [{"kind": "no-successor",
              "why": "no observed transition follows %r" % last}]}
