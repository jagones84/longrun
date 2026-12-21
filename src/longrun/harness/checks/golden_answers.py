#!/usr/bin/env python3
"""Golden set for agent answers — curated cases scored through answer grounding.

Source: the eval-reliability audit (PER-CONCEPT-AUDIT, golden set row): a
curated golden set is "cases with expected behaviour written down". Longrun
had the pinned score floor (`eval/baseline.json`) and the pin battery, but no
curated dataset of AGENT-ANSWER cases. This check owns that dataset's shape
and its scoring; the dataset itself lives in `eval/golden_answers.json`,
beside `eval/baseline.json` and `eval/gold_tasks.json`, in the same JSON
family, and carries a `version` field.

Each case: {id, question, source, expected_claims, reference_answer} —
`source` is the material the answer must ground in (one string, or a list of
strings / hit dicts), `expected_claims` are the key claims a correct answer
must make, and `reference_answer` is the curated correct answer.

Scoring reuses the EXISTING `answer_grounding` check, unchanged. A case
passes only when BOTH hold:

  (a) the answer under test (the reference answer, or a caller-supplied
      override per case) is grounded in the case's source, audited with
      the source as hits at `answer_grounding.GROUNDED_THRESHOLD`; AND
  (b) every expected claim is actually MADE by the answer: each expected
      claim is audited with the ANSWER itself as the single evidence hit,
      through the same grounding machinery and the same thresholds — no
      new threshold is introduced. A grounded answer that merely OMITS an
      expected claim therefore fails, however well it grounds in the
      source.

Expected-claim support semantics (explicit): support is FRAGMENT-LEVEL.
An expected claim containing a decimal point splits into sentence
fragments (answer_grounding's sentence splitter), and the claim counts as
made when every fragment is supported. The fragments may be satisfied
across DIFFERENT hits — for the source audit, across different source
hits; for the answer audit there is only the one answer hit, so the
fragments may come from different sentences of the answer. This is the
decimal-splitting workaround, kept deliberately: it is what lets a claim
such as "the rate is 0.8" be checked at all.

No model, no network: the Tier-0 lexical judge is the grader, so a second
run cannot flip a verdict.

Pure: dataset doc in, verdict out.
"""
from __future__ import annotations

from longrun.harness.checks import answer_grounding

FORMAT = "longrun-golden-answers/1"

REQUIRED_CASE_FIELDS = ("id", "question", "source", "expected_claims",
                        "reference_answer")


def _source_hits(case):
    """The case's source material as answer_grounding hits."""
    source = case.get("source")
    if isinstance(source, str):
        return [{"id": "%s-source" % case.get("id"), "content": source}]
    hits = []
    for i, item in enumerate(source or ()):
        if isinstance(item, dict):
            hits.append(item)
        else:
            hits.append({"id": "%s-source-%d" % (case.get("id"), i),
                         "content": str(item)})
    return hits


def load_golden(doc):
    """Validate a golden-set document. Never raises.

    `doc` = {"version": ..., "cases": [{id, question, source,
    expected_claims, reference_answer}, ...]}. Returns {"format", "ok",
    "version", "cases"} or {"format", "ok": False, "reason"}.
    """
    if not isinstance(doc, dict):
        return {"format": FORMAT, "ok": False,
                "reason": "config-error: golden set is not an object"}
    if doc.get("version") is None:
        return {"format": FORMAT, "ok": False,
                "reason": "config-error: golden set carries no version"}
    cases = doc.get("cases")
    if not isinstance(cases, list) or not cases:
        return {"format": FORMAT, "ok": False,
                "reason": "config-error: golden set has no cases"}
    seen, clean = set(), []
    for i, case in enumerate(cases):
        if not isinstance(case, dict):
            return {"format": FORMAT, "ok": False,
                    "reason": "config-error: case %d is not an object" % i}
        for field in REQUIRED_CASE_FIELDS:
            if not case.get(field):
                return {"format": FORMAT, "ok": False,
                        "reason": "config-error: case %r missing %s"
                                  % (case.get("id", i), field)}
        if not isinstance(case["expected_claims"], list):
            return {"format": FORMAT, "ok": False,
                    "reason": "config-error: case %r expected_claims not a list"
                              % case["id"]}
        if case["id"] in seen:
            return {"format": FORMAT, "ok": False,
                    "reason": "config-error: duplicate case id %r" % case["id"]}
        seen.add(case["id"])
        clean.append({k: case[k] for k in REQUIRED_CASE_FIELDS})
    return {"format": FORMAT, "ok": True, "version": doc["version"],
            "cases": clean, "count": len(clean)}


def evaluate(doc, answers=None):
    """Score every golden case through answer_grounding.

    `answers` optionally overrides the answer under test per case id (the
    reference answer is the default). Returns {"format", "version",
    "verdict": pass|fail|config-error, "threshold", "cases": [{id, score,
    grounded, passed, expected_supported, expected_total}], "passed",
    "total"}. `expected_supported` counts the expected claims the ANSWER
    itself makes (condition (b) in the module docstring), not claims the
    source supports.
    """
    loaded = load_golden(doc)
    if not loaded.get("ok"):
        return {"format": FORMAT, "verdict": "config-error",
                "reason": loaded.get("reason")}
    overrides = answers if isinstance(answers, dict) else {}
    per_case = []
    for case in loaded["cases"]:
        hits = _source_hits(case)
        answer = overrides.get(case["id"], case["reference_answer"])
        verdict = answer_grounding.audit({"hits": hits, "answer": answer})
        # (b) the answer must actually MAKE every expected claim: audit
        # each claim with the answer itself as the evidence hit.
        answer_hits = [{"id": "%s-answer" % case["id"], "content": answer}]
        expected_supported = 0
        for claim in case["expected_claims"]:
            one = answer_grounding.audit({"hits": answer_hits, "answer": claim})
            # A claim containing a decimal point splits into sentence
            # fragments; it is supported when every fragment is supported
            # (fragment-level support, possibly across different hits —
            # see the module docstring).
            if one.get("total") and one.get("supported") == one.get("total"):
                expected_supported += 1
        passed = bool(verdict.get("grounded")) \
            and expected_supported == len(case["expected_claims"])
        per_case.append({
            "id": case["id"], "score": verdict.get("score"),
            "grounded": verdict.get("grounded"), "passed": passed,
            "expected_supported": expected_supported,
            "expected_total": len(case["expected_claims"]),
        })
    passed = sum(1 for c in per_case if c["passed"])
    return {"format": FORMAT, "version": loaded["version"],
            "verdict": "pass" if passed == len(per_case) else "fail",
            "threshold": answer_grounding.GROUNDED_THRESHOLD,
            "cases": per_case, "passed": passed, "total": len(per_case)}


def audit(doc):
    """The golden set evaluated with its reference answers (check entry point)."""
    return evaluate(doc)
