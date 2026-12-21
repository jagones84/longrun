#!/usr/bin/env python3
"""Answer grounding — is every claim in an answer carried by the retrieved hits?

Frontier practice (RAGAS-style faithfulness): split a generated answer into
atomic claims and judge each claim against the retrieved context; the score is
the supported share, and an answer below a faithfulness threshold is not
grounded. Until this module, no Longrun harness check took (hits, answer):
`operational_policy.ground` judges claims against live observations,
`usage_signal` attributes usage by word overlap, and `skill_grounding` is
about agent skills. A fabricated claim riding on good retrieval passed all
of them.

This is the Tier-0, deterministic half of that check: lexical token overlap
only — no model, no network, no judgement call a second run could flip.

  * `claims(answer)` — the answer split into atomic claims (sentences).
  * `audit(data)` — data = {"hits": [{"id": ..., "content"|"text": ...}, ...],
    "answer": <str>}; returns the verdict dict: per-claim results (status
    supported/unsupported plus the ids of the hits that support the claim),
    `score` = supported / total claims, and `grounded` at
    `GROUNDED_THRESHOLD`. An empty answer has no claims: score 0.0 and not
    grounded (nothing was shown to be carried by anything).

Pure: hits + answer in; verdict out. This module lives at the harness root
(not in the report-only `checks/` zone) because the running app reaches it:
the after-stage guardrail in `harness/after_stage.py` judges final answers
with it. `harness/checks/answer_grounding.py` is a re-export shim only.
"""
from __future__ import annotations

import re

FORMAT = "longrun-answer-grounding/1"

#: An answer is grounded when at least this share of its claims is supported
#: (RAGAS-style faithfulness threshold).
GROUNDED_THRESHOLD = 0.8

#: A claim is supported by a hit when at least this share of the claim's
#: content tokens appear in that one hit.
SUPPORT_THRESHOLD = 0.6

_TOKEN = re.compile(r"[a-z0-9]+")
_SENTENCE = re.compile(r"[^.!?]+[.!?]?")

#: Function words carry no evidence; a match on them alone proves nothing.
_STOPWORDS = frozenset("""
a an and are as at be been but by for from has have he her his i if in into
is it its of on or she so than that the their them then there these they
this to was we were what when where which who will with you your
""".split())


def _tokens(text):
    """Content tokens of `text`: lowercase alphanumerics minus stopwords."""
    return {tok for tok in _TOKEN.findall(str(text or "").lower())
            if tok not in _STOPWORDS}


def claims(answer):
    """The answer split into atomic claims: one per sentence, stripped."""
    return [part.strip() for part in _SENTENCE.findall(str(answer or ""))
            if part.strip()]


def _hit_text(hit):
    if isinstance(hit, dict):
        return hit.get("content") or hit.get("text") or ""
    return str(hit or "")


def _hit_id(hit, index):
    if isinstance(hit, dict) and hit.get("id") is not None:
        return str(hit["id"])
    return "hit-%d" % index


def audit(data):
    """Judge every claim of `data['answer']` against `data['hits']`.

    A claim is supported when one single hit carries at least
    `SUPPORT_THRESHOLD` of its content tokens; the supporting hit ids are
    named on the claim. Returns `{format, verdict, grounded, score,
    threshold, total, supported, unsupported, claims, findings}` where each
    claim is `{claim, status, supporting_hits, best_overlap}`.
    """
    d = data if isinstance(data, dict) else {}
    hits = [(_hit_id(h, i), _tokens(_hit_text(h)))
            for i, h in enumerate(d.get("hits") or ())]
    results = []
    for claim in claims(d.get("answer")):
        wanted = _tokens(claim)
        supporting, best = [], 0.0
        for hit_id, carried in hits:
            if not wanted:
                break
            overlap = len(wanted & carried) / len(wanted)
            best = max(best, overlap)
            if overlap >= SUPPORT_THRESHOLD:
                supporting.append(hit_id)
        results.append({
            "claim": claim,
            "status": "supported" if supporting else "unsupported",
            "supporting_hits": supporting,
            "best_overlap": round(best, 4),
        })
    total = len(results)
    supported = sum(1 for r in results if r["status"] == "supported")
    score = round(supported / total, 4) if total else 0.0
    grounded = bool(total) and score >= GROUNDED_THRESHOLD
    if not total:
        verdict, findings = "no-claims", [{"kind": "no-claims",
                                           "why": "an empty answer grounds nothing"}]
    elif grounded:
        verdict, findings = "grounded", [{"kind": "grounded", "score": score}]
    else:
        verdict = "ungrounded"
        findings = [{"kind": "unsupported-claim", "claim": r["claim"]}
                    for r in results if r["status"] == "unsupported"]
    return {"format": FORMAT, "verdict": verdict, "grounded": grounded,
            "score": score, "threshold": GROUNDED_THRESHOLD,
            "total": total, "supported": supported,
            "unsupported": total - supported,
            "claims": results, "findings": findings}
