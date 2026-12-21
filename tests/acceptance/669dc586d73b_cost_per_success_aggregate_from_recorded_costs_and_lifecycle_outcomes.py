#!/usr/bin/env python3
"""669dc586d73b — cost per success aggregate from recorded costs and lifecycle outcomes

WHY: the per-concept audit ("Cost per success", llm-cost-routing) found the
inputs recorded — `model/costs.py` prices every call, `memory/lifecycle.py`
types every run outcome (`END_*`) — but NO aggregate divided total recorded
spend by successful outcomes, so a cheap-per-call model that retries could
look cheaper than an expensive one that succeeds first try.

The aggregate must follow the ledger's own honesty rules:
  * success is EXACTLY `lifecycle.END_GOAL_REACHED` (goal verified);
  * failed / budget-ended runs' spend counts in the NUMERATOR (it was really
    spent) but never in the denominator;
  * zero successes -> cost_per_success is None, never 0.0, never a crash;
  * unpriced rows are unknown, never fake zero spend;
  * a run/session with NO cost records is excluded cleanly (not a success,
    not a crash).

Deterministic: temp dirs, ledger rows written directly, no model, no network.
Run: python3 tests/acceptance/669dc586d73b_cost_per_success_aggregate_from_recorded_costs_and_lifecycle_outcomes.py
"""
import json
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-cps-")
os.environ["LONGRUN_COSTS_DIR"] = os.path.join(_tmp, "costs")
os.environ["LONGRUN_RUNS_DIR"] = os.path.join(_tmp, "runs")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(_tmp, "data")
os.makedirs(os.environ["LONGRUN_COSTS_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_RUNS_DIR"], exist_ok=True)

sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.memory import lifecycle  # noqa: E402
from longrun.model import costs, runmetrics  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# ------------------------------------------- A: the pure aggregate ---------
# Four tasks: two goal_reached, one model_error, one budget-ended.
# Spend: success runs 0.30+0.20 and 1.00; failed run 0.50; budget run 1.00;
# plus ONE unpriced row inside the failed run (unknown, never fake zero).
led = [
    {"run": "r-ok1", "usd": 0.30, "status": "completed"},
    {"run": "r-ok1", "usd": 0.20, "status": "completed"},
    {"run": "r-ok2", "usd": 1.00, "status": "completed"},
    {"run": "r-fail", "usd": 0.50, "status": "completed"},
    {"run": "r-fail", "usd": None, "status": "failed"},
    {"run": "r-budget", "usd": 1.00, "status": "completed"},
]
ends = [lifecycle.END_GOAL_REACHED, lifecycle.END_GOAL_REACHED,
        lifecycle.END_ERROR, lifecycle.END_BUDGET]
agg = costs.per_success(led, ends)
check("A1 successes are exactly the END_GOAL_REACHED outcomes",
      agg["successes"] == 2, agg)
check("A2 every recorded task is counted", agg["tasks"] == 4, agg)
check("A3 numerator includes failed and budget-ended spend (total 3.00)",
      agg["total_usd"] == 3.00, agg)
check("A4 cost per success is total / successes = 1.50",
      agg["cost_per_success_usd"] == 1.50, agg)
check("A5 unpriced rows are unknown, not zero spend",
      agg["priced_calls"] == 5 and agg["unknown_calls"] == 1, agg)

# ------------------------------------------- B: zero successes -------------
agg0 = costs.per_success(led, [lifecycle.END_ERROR, lifecycle.END_BUDGET,
                               lifecycle.END_INCOMPLETE, lifecycle.END_BLOCKED])
check("B1 zero successes -> cost_per_success is None (no ZeroDivision, no 0.0)",
      agg0["cost_per_success_usd"] is None and agg0["successes"] == 0, agg0)
check("B2 the spend is still reported when nothing succeeded",
      agg0["total_usd"] == 3.00, agg0)

# ------------------------------------------- C: no cost records ------------
agge = costs.per_success([], [lifecycle.END_GOAL_REACHED])
check("C1 no cost records -> None, cleanly (no fake zero, no crash)",
      agge["cost_per_success_usd"] is None and agge["total_usd"] is None
      and agge["calls"] == 0, agge)
check("C2 no records and no outcomes -> None",
      costs.per_success([], [])["cost_per_success_usd"] is None,
      costs.per_success([], []))
agg_unpriced = costs.per_success([{"run": "r1", "usd": None}],
                                 [lifecycle.END_GOAL_REACHED])
check("C3 successes with only unpriced rows -> None, never 0.0",
      agg_unpriced["cost_per_success_usd"] is None
      and agg_unpriced["successes"] == 1, agg_unpriced)

# ------------------------------------------- D: the session read path ------


def write_ledger(session, rows):
    # A current `ts` is required: `_load` drops rows outside the retention
    # window, exactly as it does for rows `record` wrote long ago.
    rows = [dict(r, ts=time.time()) for r in rows]
    with open(costs.path(session), "w", encoding="utf-8") as f:
        json.dump(rows, f)


write_ledger("s-mix", [{"run": "r1", "usd": 1.25, "status": "completed"},
                       {"run": "r1", "usd": 0.75, "status": "completed"}])
one = costs.cost_per_success("s-mix", end=lifecycle.END_GOAL_REACHED)
check("D1 one successful session: cost_per_success is its total spend",
      one["cost_per_success_usd"] == 2.00 and one["successes"] == 1, one)

write_ledger("s-budget", [{"run": "r9", "usd": 0.75, "status": "completed"}])
bud = costs.cost_per_success("s-budget", end=lifecycle.END_BUDGET)
check("D2 a budget-ended session spends but is not a success",
      bud["cost_per_success_usd"] is None and bud["successes"] == 0
      and bud["total_usd"] == 0.75, bud)

none_agg = costs.cost_per_success("s-ghost", end=lifecycle.END_GOAL_REACHED)
check("D3 a session with no cost records is excluded, not a success",
      none_agg["cost_per_success_usd"] is None and none_agg["successes"] == 0
      and none_agg["calls"] == 0, none_agg)

# Default outcome derivation: the session's LIVE lifecycle end (runmetrics).
runmetrics.start("s-budget")
runmetrics.finish("s-budget", outcome="done", stop_reason="budget")
derived = costs.cost_per_success("s-budget")
check("D4 without an explicit end, the lifecycle outcome is derived",
      derived["successes"] == 0 and derived["cost_per_success_usd"] is None,
      derived)

# summary() — the surface /api/costs and the cost tool already serve — carries it.
summ = costs.summary("s-mix", end=lifecycle.END_GOAL_REACHED)
check("D5 summary() carries the cost_per_success block",
      (summ.get("cost_per_success") or {}).get("cost_per_success_usd") == 2.00,
      summ.get("cost_per_success"))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
