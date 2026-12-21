#!/usr/bin/env python3
"""After-stage SHADOW scorer — a small local decision model, logged only.

The Jev shadow pilot (operator-approved 2026-12-21, SHADOW-ONLY): alongside
the deterministic lexical grounding audit (`answer_grounding.audit()`),
score the same claims with a small LOCAL decision model and record both
verdicts side by side, so the agreement can be MEASURED before anyone
trusts the small model with a decision. Research basis (arXiv survey,
2026-12-21): small decision models are orders of magnitude cheaper per
decision, but generative verifiers beat score heads on hard verification —
so this scorer is never promoted by this module: it produces a record,
never a decision.

The scorer: per claim, the maximum cosine similarity between the claim's
embedding and any retrieved hit's embedding; a claim is `supported` at
`SUPPORT_THRESHOLD`; the answer score is the supported share and the
answer-level `grounded` flag reuses `answer_grounding.GROUNDED_THRESHOLD`
— the exact granularity and threshold of the audit it shadows.

The model is the one longrun ALREADY loads for memory recall:
`all-MiniLM-L6-v2` (sentence-transformers, 384d), loaded through
`memory.memory.embed_batch()` — local files only, so a turn never
downloads weights, never touches the network and never spends API credit.
When no embedder is available this module raises and the CALLER
(`after_stage.evaluate`) records the failure and delivers the answer
untouched: the shadow is fail-open by contract, and absent — never wrong
in a way that matters — when its model is missing.

Calibration (measured 2026-12-21 on eval/golden_answers.json, this host):
reference-answer claims scored cosine 0.42–0.93 against their source;
fabricated claims (quantum mainframe / dolphin committee, and a fabricated
sentence appended to a true answer) scored −0.11–0.30. SUPPORT_THRESHOLD
0.35 sits between the two distributions with margin on both sides.
"""
from __future__ import annotations

import time

from longrun.harness import answer_grounding

FORMAT = "longrun-after-stage-shadow/1"

#: The local embedding model, already loaded by memory recall (memory.py).
MODEL_ID = "all-MiniLM-L6-v2"

#: A claim is shadow-supported when its best hit cosine reaches this.
#: Calibration evidence in the module docstring; NOT the grounding
#: threshold (that one is answer-level and lives in answer_grounding).
SUPPORT_THRESHOLD = 0.35


def _default_embed(texts):
    """Embed `texts` through longrun's own public embedding surface.

    `memory.embed_batch` is the one embedding entry the running app
    already uses: sentence-transformers (the cached local MiniLM) first,
    then the local router endpoint, then bag-of-words. Raises when no
    backend produced vectors, so the caller can fail open."""
    from longrun.memory.memory import embed_batch
    vecs = embed_batch(list(texts))
    if vecs is None:
        raise RuntimeError("local embedder unavailable (no cached %s)" % MODEL_ID)
    return vecs


def _hit_text(hit):
    if isinstance(hit, dict):
        return hit.get("content") or hit.get("text") or ""
    return str(hit or "")


def _hit_id(hit, index):
    if isinstance(hit, dict) and hit.get("id") is not None:
        return str(hit["id"])
    return "hit-%d" % index


def score(answer, hits, embed_fn=None):
    """Shadow-score `answer`'s claims against `hits`. Returns the record.

    `{format, model, score, grounded, threshold, support_threshold,
    supported, total, claims: [{claim, score, supported, best_hit}],
    latency_ms}` — the same claim split and answer-level threshold as
    `answer_grounding.audit()`, so the two verdicts compare claim by
    claim. Raises on any embedder failure; the caller fails open.

    DECISION SOURCE (2026-12-21): the scorer is resolved through the
    ONE decision role (`roles.decision.model`, model/decision_source.py)
    like every other shadow. A CHAT decision source serves support
    itself (per-claim judge verdicts, `_score_judge`). Any other source
    — an embedding ref, a choice-only jevlike, or no role at all —
    leaves THIS embedding scorer in place: claim support is an
    embedding capability, and a choice-only model must not be forced
    into a verdict it cannot ground. An injected `embed_fn` (tests)
    always takes the embedding path directly.
    """
    if embed_fn is None:
        try:
            from longrun.model import decision_source
            judge = decision_source.support_scorer()
        except Exception:  # noqa: BLE001 — resolution must never break
            judge = None
        if judge is not None:
            return _score_judge(answer, hits, judge)
    started = time.perf_counter()
    embed = embed_fn or _default_embed
    claim_texts = answer_grounding.claims(answer)
    hit_texts = [_hit_text(h) for h in (hits or ())]
    vecs = embed(claim_texts + hit_texts)
    import numpy as np
    vecs = np.asarray(vecs, dtype=float)
    norms = np.linalg.norm(vecs, axis=1, keepdims=True)
    norms[norms == 0.0] = 1.0
    vecs = vecs / norms
    claim_vecs, hit_vecs = vecs[:len(claim_texts)], vecs[len(claim_texts):]
    results = []
    for i, claim in enumerate(claim_texts):
        best, best_hit = 0.0, None
        if len(hit_vecs):
            sims = hit_vecs @ claim_vecs[i]
            j = int(np.argmax(sims))
            best, best_hit = float(sims[j]), _hit_id(list(hits)[j], j)
        results.append({"claim": claim, "score": round(best, 4),
                        "supported": bool(best >= SUPPORT_THRESHOLD),
                        "best_hit": best_hit})
    total = len(results)
    supported = sum(1 for r in results if r["supported"])
    share = round(supported / total, 4) if total else 0.0
    return {"format": FORMAT, "model": MODEL_ID,
            "score": share,
            "grounded": bool(total) and share >= answer_grounding.GROUNDED_THRESHOLD,
            "threshold": answer_grounding.GROUNDED_THRESHOLD,
            "support_threshold": SUPPORT_THRESHOLD,
            "supported": supported, "total": total,
            "claims": results,
            "latency_ms": round((time.perf_counter() - started) * 1000.0, 2)}


def _score_judge(answer, hits, judge_fn):
    """Support record from a CHAT decision source's per-claim verdicts.

    Same record shape as the embedding scorer, so the two verdicts
    compare claim by claim; `model` names the decision ref and
    `support_threshold` is None — a judge gives verdicts, not cosines,
    so there is no per-claim threshold to report. Raises when the judge
    answers nothing at all: the caller records the failure and delivers
    the answer untouched (fail-open), rather than silently mixing a
    second scorer into the measurement.
    """
    started = time.perf_counter()
    claim_texts = answer_grounding.claims(answer)
    evidence = [_hit_text(h) for h in (hits or ())]
    verdicts = judge_fn(claim_texts, evidence)
    if verdicts is None:
        raise RuntimeError("decision judge produced no support verdicts")
    src = {}
    try:
        from longrun.model import decision_source
        src = decision_source.resolve() or {}
    except Exception:  # noqa: BLE001 — the record must not fail on this
        src = {}
    results = [{"claim": v.get("claim"), "score": v.get("score"),
                "supported": bool(v.get("supported")), "best_hit": None}
               for v in verdicts]
    total = len(results)
    supported = sum(1 for r in results if r["supported"])
    share = round(supported / total, 4) if total else 0.0
    return {"format": FORMAT, "model": src.get("ref") or "decision-judge",
            "score": share,
            "grounded": bool(total) and share >= answer_grounding.GROUNDED_THRESHOLD,
            "threshold": answer_grounding.GROUNDED_THRESHOLD,
            "support_threshold": None,
            "supported": supported, "total": total,
            "claims": results,
            "latency_ms": round((time.perf_counter() - started) * 1000.0, 2)}
