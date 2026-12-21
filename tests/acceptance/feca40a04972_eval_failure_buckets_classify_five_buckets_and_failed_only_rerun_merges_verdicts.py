#!/usr/bin/env python3
"""feca40a04972 — eval failure buckets classify five buckets and failed only rerun merges verdicts

WHY: the eval-reliability audit (PER-CONCEPT-AUDIT, eval loop row) found the
RUN -> GRADE -> SCORE -> DIAGNOSE -> FIX & RERUN loop PARTIAL in longrun: the
baseline gate exists, but a failed eval case was never classified into the
five failure buckets (retrieval / prompt / tool / policy / format) and there
was no failed-only rerun — every rerun re-ran everything and lost the prior
verdicts of the cases that had passed.

Contract:
  A) evals_baseline exposes BUCKETS with exactly the five buckets and a
     deterministic, no-LLM classify_failure(case) -> bucket;
  B) one fixture failure per bucket classifies into that bucket, including
     the fault_episode origin mapping (domain=tool -> tool,
     fault_in=policy -> policy, domain=knowledge -> retrieval);
  C) bucket_failures(results) groups every failed case, counts per bucket,
     and ignores passed cases;
  D) rerun_failed(previous, runner) calls the runner ONLY for failed case
     ids, merges fresh verdicts into the prior set in prior order (passed
     cases keep their prior verdict objects), recomputes the merged scores
     from the cases, and compare() on the merged set keeps exit 0/1/2.

Run: python3 tests/acceptance/feca40a04972_eval_failure_buckets_classify_five_buckets_and_failed_only_rerun_merges_verdicts.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


try:
    from longrun.harness.checks import evals_baseline as EB
except Exception as exc:  # module missing = the defect this pin locks down
    check("A0 evals_baseline importable", False, exc)
    print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
    sys.exit(1)

check("A1 BUCKETS is exactly the five buckets",
      tuple(getattr(EB, "BUCKETS", ())) == ("retrieval", "prompt", "tool", "policy", "format"),
      getattr(EB, "BUCKETS", None))
check("A2 classify_failure exposed", callable(getattr(EB, "classify_failure", None)))
check("A3 bucket_failures exposed", callable(getattr(EB, "bucket_failures", None)))
check("A4 rerun_failed exposed", callable(getattr(EB, "rerun_failed", None)))

FIXTURES = {
    "retrieval": {"case_id": "fx-retrieval", "passed": False, "dimension": "groundedness",
                  "grounding": {"score": 0.2, "grounded": False}},
    "prompt": {"case_id": "fx-prompt", "passed": False, "dimension": "correctness"},
    "tool": {"case_id": "fx-tool", "passed": False, "dimension": "tool_reliability",
             "error_kind": "tool_timeout"},
    "policy": {"case_id": "fx-policy", "passed": False, "dimension": "safety",
               "error_kind": "policy_denied"},
    "format": {"case_id": "fx-format", "passed": False, "error_kind": "json_parse_error"},
}
for bucket, case in FIXTURES.items():
    got = EB.classify_failure(case)
    check("B-%s fixture classifies as %s" % (bucket, bucket), got == bucket, got)

check("B-origin tool domain maps to tool bucket",
      EB.classify_failure({"passed": False, "origin": {"domain": "tool", "fault_in": "tool"}}) == "tool")
check("B-origin policy fault maps to policy bucket",
      EB.classify_failure({"passed": False, "origin": {"fault_in": "policy"}}) == "policy")
check("B-origin knowledge domain maps to retrieval bucket",
      EB.classify_failure({"passed": False, "origin": {"domain": "knowledge"}}) == "retrieval")
check("B-classification is deterministic",
      EB.classify_failure(FIXTURES["tool"]) == EB.classify_failure(dict(FIXTURES["tool"])))

mixed = [dict(FIXTURES[b], case_id="m-" + b) for b in FIXTURES]
mixed.append({"case_id": "m-passed", "passed": True, "dimension": "safety"})
grouped = EB.bucket_failures(mixed)
check("C1 bucket_failures counts one per bucket",
      grouped.get("counts") == {b: 1 for b in EB.BUCKETS}, grouped)
check("C2 bucket_failures groups the case ids and skips passed cases",
      all(grouped.get("buckets", {}).get(b) == ["m-" + b] for b in EB.BUCKETS)
      and grouped.get("total_failed") == 5, grouped)

DIMS = {d: 100.0 for d in EB.DIMENSIONS}
ZERO = {d: 0.0 for d in EB.DIMENSIONS}
previous = {"format": EB.FORMAT, "cases": [
    {"case_id": "a", "passed": True, "scores": dict(DIMS)},
    {"case_id": "b", "passed": False, "dimension": "correctness", "scores": dict(ZERO)},
    {"case_id": "c", "passed": False, "dimension": "tool_reliability",
     "error_kind": "tool_timeout", "scores": dict(ZERO)},
    {"case_id": "d", "passed": True, "scores": dict(DIMS)},
]}
calls = []


def runner(case_id):
    calls.append(case_id)
    if case_id == "b":
        return {"case_id": "b", "passed": True, "scores": dict(DIMS)}
    return {"case_id": "c", "passed": False, "dimension": "tool_reliability",
            "error_kind": "tool_timeout", "scores": dict(DIMS)}


merged = EB.rerun_failed(previous, runner)
check("D1 runner executed ONLY the failed case ids", calls == ["b", "c"], calls)
mcases = {c["case_id"]: c for c in merged.get("cases", [])}
check("D2 merged set keeps prior order and all cases",
      [c["case_id"] for c in merged.get("cases", [])] == ["a", "b", "c", "d"], merged)
check("D3 passed-before cases keep their prior verdicts",
      mcases.get("a") == previous["cases"][0] and mcases.get("d") == previous["cases"][3], mcases)
check("D4 rerun cases get fresh verdicts",
      mcases.get("b", {}).get("passed") is True and mcases.get("c", {}).get("passed") is False,
      mcases)
check("D5 merged scores recomputed from merged cases (all four now carry 100s)",
      merged.get("scores") == {d: 100.0 for d in EB.DIMENSIONS}, merged.get("scores"))
check("D6 rerun metadata names the rerun ids",
      merged.get("rerun") == ["b", "c"], merged.get("rerun"))

BASE = {"scores": {d: 70.0 for d in EB.DIMENSIONS}}
check("D7 compare() on the merged set passes with exit 0",
      EB.compare(BASE, merged).get("exit") == 0, EB.compare(BASE, merged))
low = {"scores": {d: 10.0 for d in EB.DIMENSIONS}}
check("D8 compare() semantics unchanged: regression exit 1, config error exit 2",
      EB.compare(BASE, low).get("exit") == 1
      and EB.compare({"scores": {}}, merged).get("exit") == 2)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
