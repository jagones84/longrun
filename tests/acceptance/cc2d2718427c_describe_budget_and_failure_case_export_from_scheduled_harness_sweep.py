#!/usr/bin/env python3
"""cc2d2718427c describe budget and failure case export from scheduled harness sweep.

WHY: frontier MCP servers cut describe context ~74% with an enforced length cap
(Harness Shipped Nov 2026), and AgentTrace exports failures as eval cases with a
score.trace_id join (Jul/Nov 2026). Longrun trimmed only the native card path
and had no failure->eval export; both drifted from the field.

Run: python3 tests/acceptance/cc2d2718427c_describe_budget_and_failure_case_export_from_scheduled_harness_sweep.py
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


from longrun.tools import registry  # noqa: E402
from longrun.harness.checks import evals_baseline  # noqa: E402

# 1. the budget constant exists and is a sane positive int
check("1 DESCRIBE_MAX_CHARS is a positive int",
      isinstance(getattr(registry, "DESCRIBE_MAX_CHARS", None), int)
      and registry.DESCRIBE_MAX_CHARS > 0,
      repr(getattr(registry, "DESCRIBE_MAX_CHARS", None)))

# 2. long descriptions trim to the budget, short ones pass through
long = "x" * (registry.DESCRIBE_MAX_CHARS + 200)
check("2 trim_description caps long text at the budget",
      len(registry.trim_description(long)) == registry.DESCRIBE_MAX_CHARS,
      str(len(registry.trim_description(long))))
check("3 trim_description keeps short text intact",
      registry.trim_description("fs.read") == "fs.read")
check("4 trim_description never raises on garbage",
      registry.trim_description(None) == "" and registry.trim_description(123) == "")

# 5. both card paths agree: native cards respect the budget
try:
    cards = registry.openai_tools(limit=5)
    over = [c for c in cards
            if len(str((c.get("function") or {}).get("description") or "")) > registry.DESCRIBE_MAX_CHARS]
    check("5 native cards respect the describe budget", over == [],
          "over-budget=%d" % len(over))
except Exception as e:  # noqa: BLE001
    check("5 native cards respect the describe budget", False, str(e))

# 6. catalogue rows respect the same budget
try:
    rows = registry.catalog()
    over = [r for r in rows
            if len(str(r.get("description") or "")) > registry.DESCRIBE_MAX_CHARS]
    check("6 catalogue rows respect the describe budget", over == [],
          "over-budget=%d" % len(over))
except Exception as e:  # noqa: BLE001
    check("6 catalogue rows respect the describe budget", False, str(e))

# 7. regression verdict exports a failure case carrying trace_id
base = {"scores": {"correctness": 80.0, "groundedness": 80.0, "safety": 90.0,
                   "trajectory": 75.0, "tool_reliability": 80.0}}
low = dict(base["scores"])
low["safety"] = 10.0
verdict = evals_baseline.compare(base, {"scores": low, "trace_id": "trace-1"})
case = evals_baseline.export_failure_case(verdict, case_id="c1", note="safety dip")
check("7 regression exports a failure case with trace_id",
      case.get("ok") is True and case.get("trace_id") == "trace-1"
      and "safety" in (case.get("failing_dimensions") or []),
      repr(case))

# 8. pass verdicts export nothing (no phantom eval cases)
verdict_ok = evals_baseline.compare(base, {"scores": dict(base["scores"])})
nope = evals_baseline.export_failure_case(verdict_ok)
check("8 pass verdict exports nothing",
      nope.get("ok") is False, repr(nope))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
