#!/usr/bin/env python3
"""Preset audit — a harness that decides for the model cages a frontier model.

Source: arXiv:2612.02442, "Freehand: The Bitter Lesson Comes to Agent Harnesses".
Its thesis: mainstream harnesses "decide a great deal on the model's behalf — prompts
prescribe how to approach a task, tool suites and timeouts fix how to act, and
threshold compaction decides what to remember — and every such decision is fixed
before the model has seen the task. For weaker models these presets are a crutch; for
frontier models they become a cage." Freehand's one rule is to give the model "a
shell, its own memory, and a meter" and let it decide the rest; it beat the
first-party harness of every model "by 5.1 points on average at 49% lower cost" and
ran fastest. "As models grow stronger, the best harness is the one that decides the
least."

This module is the deterministic half.

  * `audit(doc)` — takes a harness's PRE-COMMITTED presets and the model tier and
    names the decisions the harness takes away from the model: a harness-decided,
    NON-overridable preset is a CAGE for a frontier model (a crutch for a weak one).
  * `dominance(doc)` — takes two arms' (score, cost, time) and reports whether the
    preset-light arm DOMINATES — better AND cheaper AND faster at once, the paper's
    result against every first-party harness.

Pure: presets/arms in, findings out. Nothing is fetched or invented.
"""
from __future__ import annotations

FORMAT = "longrun-preset-audit/1"

#: The decisions the paper lists as fixed before the model sees the task.
KINDS = ("prompt", "tools", "timeout", "compaction", "other")

#: Model tiers the paper distinguishes: a weak model WANTS the presets, a frontier
#: model is caged by them; an unmeasured tier is neither read as free nor as weak.
TIERS = ("weak", "frontier", "unknown")


def _tier(value):
    """Normalize a model tier to weak|frontier|unknown (unknown is the default)."""
    token = str(value if value is not None else "").strip().lower()
    return token if token in TIERS else "unknown"


def audit(doc):
    """Name the decisions the harness removes from the model.

    `doc`: {"model_tier": "weak"|"frontier"|"unknown",
    "presets": [{"name", "kind", "decided_by":"harness"|"model",
    "overridable":bool}, ...]}. A preset the model decides itself is FREE; one the
    harness decides but the model may OVERRIDE is a soft default; one the harness
    decides and the model cannot override is HARD. Returns
    `{format, verdict, model_tier, hard, soft, free}`. Verdict is `caged` when a
    FRONTIER model still carries a HARD preset (a choice it could make itself),
    `scaffolded` when a weak/unknown model carries hard presets (the paper's
    crutch), `free` when nothing is pre-decided against the model.
    """
    d = doc if isinstance(doc, dict) else {}
    tier = _tier(d.get("model_tier"))
    hard, soft, free = [], [], []
    for row in d.get("presets") or []:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "?").strip()
        kind = str(row.get("kind") or "other").strip().lower()
        if kind not in KINDS:
            kind = "other"
        by = str(row.get("decided_by") or "harness").strip().lower()
        item = {"name": name, "kind": kind}
        if by == "model":
            free.append(item)
        elif row.get("overridable") is True:
            soft.append(item)
        else:
            hard.append(item)
    if tier == "frontier" and hard:
        verdict = "caged"
    elif hard or soft:
        verdict = "scaffolded"
    else:
        verdict = "free"
    return {"format": FORMAT, "verdict": verdict, "model_tier": tier,
            "hard": hard, "soft": soft, "free": free}


def _num(row, key):
    try:
        return float((row or {}).get(key))
    except (TypeError, ValueError, AttributeError):
        return None


def dominance(doc):
    """Does the preset-light arm dominate — better AND cheaper AND faster?

    `doc`: {"baseline": {"score","cost","time"}, "candidate": {"score","cost","time"}}.
    `candidate` is the arm under test (e.g. the preset-light harness). Returns
    `{format, better, cheaper, faster, dominant, verdict, score_delta, cost_ratio,
    time_ratio}`: `dominant` when the candidate is at least as good on all three and
    strictly better on at least one — the paper's "better, cheaper, and faster at
    the same time" — else `tradeoff`. A missing figure is `insufficient-input`, so a
    half-recorded comparison can never pass as a dominance claim.
    """
    d = doc if isinstance(doc, dict) else {}
    base, cand = d.get("baseline") or {}, d.get("candidate") or {}
    bs, cs = _num(base, "score"), _num(cand, "score")
    bc, cc = _num(base, "cost"), _num(cand, "cost")
    bt, ct = _num(base, "time"), _num(cand, "time")
    if None in (bs, cs, bc, cc, bt, ct):
        return {"format": FORMAT, "verdict": "insufficient-input"}
    better, cheaper, faster = cs >= bs, cc <= bc, ct <= bt
    stricter = cs > bs or cc < bc or ct < bt
    dominant = bool(better and cheaper and faster and stricter)
    return {"format": FORMAT, "better": better, "cheaper": cheaper, "faster": faster,
            "dominant": dominant,
            "verdict": "dominant" if dominant else "tradeoff",
            "score_delta": round(cs - bs, 4),
            "cost_ratio": round(cc / bc, 4) if bc else None,
            "time_ratio": round(ct / bt, 4) if bt else None}
