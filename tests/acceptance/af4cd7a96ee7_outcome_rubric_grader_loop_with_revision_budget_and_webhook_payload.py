#!/usr/bin/env python3
"""af4cd7a96ee7 — outcome rubric grader loop with revision budget and webhook payload

WHY: Longrun had turn_verify/judge/rubric_verification but no explicit
Outcome object (rubric + revision budget + grader verdict + webhook) as in
Anthropic Outcomes (May 2026 public beta). This pins it.

Run: python3 tests/acceptance/af4cd7a96ee7_outcome_rubric_grader_loop_with_revision_budget_and_webhook_payload.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.harness.checks import outcome

oc = outcome.define_outcome("report", ["states the numbers", "names the gaps"], max_iters=2)
check("define_outcome keeps 2 criteria and budget 2",
      len(oc["criteria"]) == 2 and oc["max_iters"] == 2, repr(oc))

g1 = outcome.grade(oc, {"C1": {"met": True}, "C2": {"met": False, "gap": "no gap section"}}, attempt=1)
check("grader returns revise while budget remains",
      g1["verdict"] == "revise" and len(g1["gaps"]) == 1, repr(g1))

g2 = outcome.grade(oc, {"C1": {"met": True}, "C2": {"met": False, "gap": "no gap section"}}, attempt=2)
check("grader returns fail when budget exhausted",
      g2["verdict"] == "fail", repr(g2))

g3 = outcome.grade(oc, {"C1": {"met": True}, "C2": {"met": True}}, attempt=1)
check("grader returns pass when all met", g3["verdict"] == "pass", repr(g3))

g4 = outcome.grade(oc, {"C1": {"met": True}}, attempt=1)
check("missing judgment is UNMET (no over-acceptance)",
      g4["verdict"] == "revise" and any(r["id"] == "C2" and not r["met"] for r in g4["rows"]), repr(g4))

g5 = outcome.grade(oc, {}, attempt=9)
check("empty judgments with spent budget is fail", g5["verdict"] == "fail", repr(g5))

wh = outcome.webhook_payload("OUT-1", "pass")
check("webhook event names the verdict",
      wh["event"] == "outcome.pass" and wh["outcome_id"] == "OUT-1", repr(wh))
wh2 = outcome.webhook_payload("OUT-1", "bogus")
check("webhook coerces unknown verdict to fail", wh2["verdict"] == "fail", repr(wh2))
check("outcome never raises on garbage",
      outcome.define_outcome("", None)["criteria"] == []
      and outcome.grade(None, None)["verdict"] == "fail")

g6 = outcome.grade(oc, {"C1": "yes", "C2": 42}, attempt=1)
check("non-dict judgment is UNMET with default gap, never raises",
      g6["verdict"] == "revise" and all(not r["met"] and r["gap"] == "no passing evidence" for r in g6["rows"]), repr(g6))
check("non-dict outcome never raises and fails",
      outcome.grade("str", {} )["verdict"] == "fail"
      and outcome.grade(42, {"C1": {"met": True}})["verdict"] == "fail")
check("grade clamps max_iters to 1..10",
      outcome.grade({"criteria": [{"id": "C1", "text": "x"}], "max_iters": 999}, {})["max_iters"] == 10
      and outcome.grade({"criteria": [{"id": "C1", "text": "x"}], "max_iters": 0}, {})["max_iters"] == 1)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
