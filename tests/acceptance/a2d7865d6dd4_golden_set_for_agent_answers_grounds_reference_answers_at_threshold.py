#!/usr/bin/env python3
"""a2d7865d6dd4 — golden set for agent answers grounds reference answers at threshold

WHY: the eval-reliability audit (PER-CONCEPT-AUDIT, golden set row) found
longrun PARTIAL: a pinned score floor (eval/baseline.json) and the pin battery
exist, but there was no curated, versioned golden dataset of AGENT-ANSWER
cases — question, source material, expected key claims — scored through the
existing answer_grounding check.

Contract:
  A) eval/golden_answers.json loads through the golden_answers harness check:
     versioned, >= 12 cases, each with id / question / source /
     expected_claims / reference_answer;
  B) evaluate() scores every case's reference answer through
     answer_grounding and every case reaches GROUNDED_THRESHOLD, with every
     expected claim supported by the case's own source material;
  C) a deliberately corrupted answer (fabricated claims the source does not
     carry) for the same case scores BELOW the threshold and the case fails.

Run: python3 tests/acceptance/a2d7865d6dd4_golden_set_for_agent_answers_grounds_reference_answers_at_threshold.py
"""
import json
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
    from longrun.harness.checks import answer_grounding as AG
    from longrun.harness.checks import golden_answers as GA
except Exception as exc:  # module missing = the defect this pin locks down
    check("A0 golden_answers importable", False, exc)
    print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
    sys.exit(1)

check("A1 FORMAT declared", getattr(GA, "FORMAT", None) == "longrun-golden-answers/1",
      getattr(GA, "FORMAT", None))
check("A2 load_golden and evaluate exposed",
      callable(getattr(GA, "load_golden", None)) and callable(getattr(GA, "evaluate", None)))

path = os.path.join(REPO, "eval", "golden_answers.json")
try:
    with open(path, encoding="utf-8") as fh:
        doc = json.load(fh)
except OSError as exc:
    check("A3 shipped eval/golden_answers.json exists", False, exc)
    print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
    sys.exit(1)

loaded = GA.load_golden(doc)
check("A3 shipped golden set loads clean", loaded.get("ok") is True, loaded)
check("A4 dataset carries a version field", bool(loaded.get("version")), loaded.get("version"))
cases = loaded.get("cases") or []
check("A5 at least 12 cases", len(cases) >= 12, len(cases))
check("A6 every case has id/question/source/expected_claims/reference_answer",
      all(c.get("id") and c.get("question") and c.get("source")
          and c.get("expected_claims") and c.get("reference_answer") for c in cases),
      [c.get("id") for c in cases])
check("A7 case ids are unique", len({c["id"] for c in cases}) == len(cases))

report = GA.evaluate(doc)
check("B1 evaluate verdict is pass", report.get("verdict") == "pass", report.get("verdict"))
per = report.get("cases") or []
check("B2 every case scored at/above the grounding threshold",
      len(per) == len(cases)
      and all(c.get("score", 0) >= AG.GROUNDED_THRESHOLD for c in per),
      [(c.get("id"), c.get("score")) for c in per])
check("B3 every expected claim is supported by its case source",
      all(c.get("expected_supported") == c.get("expected_total") for c in per),
      [(c.get("id"), c.get("expected_supported"), c.get("expected_total")) for c in per])

first = cases[0]
corrupt = ("The harness runs on a quantum mainframe orbiting Mars. "
           "Its routing is decided by a committee of dolphins.")
bad = GA.evaluate(doc, answers={first["id"]: corrupt})
bper = {c["id"]: c for c in bad.get("cases") or []}
check("C1 corrupted answer scores below the threshold",
      bper.get(first["id"], {}).get("score", 1) < AG.GROUNDED_THRESHOLD, bper.get(first["id"]))
check("C2 corrupted case fails and the set verdict is fail",
      bper.get(first["id"], {}).get("passed") is False and bad.get("verdict") == "fail",
      bad.get("verdict"))
check("C3 other cases are untouched by the override",
      all(c.get("passed") for c in bad.get("cases") or [] if c["id"] != first["id"]))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
