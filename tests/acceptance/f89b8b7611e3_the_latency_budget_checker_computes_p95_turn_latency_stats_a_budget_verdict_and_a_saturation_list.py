#!/usr/bin/env python3
"""f89b8b7611e3 — the latency budget checker computes p95 turn-latency stats, a budget verdict and a saturation list

Source: the carried gap `G-02` (2026-12-22 frontier, re-checked 2026-12-25).
The harness accounts tokens and cost (`model/costs.py`) but no turn latency, so a
saturated router or a slow provider presents as a user-visible stall, not an
alarm. `harness/checks/latency_budget.py` is the pure, report-only half: a
caller-supplied record of turn latencies in, a deterministic percentile budget
verdict out, reached through `python3 forge.py latency-budget <action> FILE.json`.

This pin fixes the contract:

  1. `FORMAT` is the group's result-format string; every verdict carries it;
  2. `percentile` interpolates linearly and returns None on an empty set;
  3. `stats` reports count/mean/p50/p95/p99/max over the recorded turns;
  4. `budget` is within-budget at or under the ceiling, over-budget above it;
  5. an empty record is `insufficient-data`, never a silent green;
  6. `saturation` names only the breaching turns, worst first;
  7. a small sample is flagged, not scored as a figure;
  8. the CLI route exists and `cmd_harness` classifies the group as a round.

Anti-vacuity: `percentile` is exercised on an empty list and a single value.

Deterministic: no server, no model, no network.
Run: python3 tests/acceptance/f89b8b7611e3_the_latency_budget_checker_computes_p95_turn_latency_stats_a_budget_verdict_and_a_saturation_list.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-1291-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_tmp, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")
os.makedirs(os.environ["LONGRUN_CONFIG_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.harness.checks import latency_budget as LB  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


def near(a, b):
    return isinstance(a, (int, float)) and abs(a - b) < 1e-6


TURNS = [{"turn": i, "latency_ms": v} for i, v in enumerate([10, 20, 30, 40])]

# ---- 0. anti-vacuity --------------------------------------------------------
check("self-test: percentile of an empty set is None", LB.percentile([], 95) is None)
check("self-test: percentile of a single value is that value",
      near(LB.percentile([5], 95), 5.0))

# ---- 1. contract ------------------------------------------------------------
check("FORMAT is a non-empty result-format string",
      isinstance(LB.FORMAT, str) and LB.FORMAT.strip() != "")
check("percentile interpolates linearly",
      near(LB.percentile([10, 20, 30, 40], 50), 25.0)
      and near(LB.percentile([10, 20, 30, 40], 95), 38.5))

s = LB.stats(TURNS)
check("stats reports count/mean/p50/p95/p99/max",
      s["count"] == 4 and near(s["mean"], 25.0) and near(s["p50"], 25.0)
      and near(s["p95"], 38.5) and near(s["p99"], 39.7) and near(s["max"], 40.0), s)
check("stats carries the module FORMAT", s["format"] == LB.FORMAT)
check("stats over an empty set reports count 0 and no figures",
      LB.stats([])["count"] == 0 and LB.stats([])["p95"] is None)

# ---- 2. the budget verdict --------------------------------------------------
under = LB.budget({"turns": TURNS}, p95_budget_ms=100.0)
check("a p95 at or under the ceiling is within-budget",
      under["verdict"] == "within-budget" and under["over_by_ms"] == 0.0, under)
over = LB.budget({"turns": TURNS}, p95_budget_ms=30.0)
check("a p95 above the ceiling is over-budget and carries the excess",
      over["verdict"] == "over-budget" and near(over["over_by_ms"], 8.5), over)
check("an over-budget verdict names the breach",
      any(f["kind"] == "p95-breach" for f in over["findings"]), over)
check("a small sample is flagged, not scored as a figure",
      any(f["kind"] == "small-sample" for f in over["findings"]), over["findings"])
check("the ceiling defaults when none is supplied",
      near(LB.budget({"turns": TURNS})["p95_budget_ms"], LB.DEFAULT_P95_MS))

# ---- 3. an empty record is insufficient-data, not a green -------------------
empty = LB.budget({"turns": []})
check("an empty record is insufficient-data and says why",
      empty["verdict"] == "insufficient-data"
      and any(f["kind"] == "no-turns" for f in empty["findings"]), empty)
check("the module never raises on a malformed record",
      LB.budget({"turns": ["x", 3, {"latency_ms": "nope"}]})["verdict"] == "insufficient-data")

# ---- 4. saturation names the breaching turns, worst first -------------------
sat = LB.saturation({"turns": TURNS}, p95_budget_ms=25.0)
check("saturation counts only the breaches",
      sat["breaches"] == 2 and [r["turn"] for r in sat["worst"]] == [3, 2], sat)
check("a breach reports its excess over the ceiling",
      near(sat["worst"][0]["over_ms"], 15.0), sat)

# ---- 5. advise maps a harness profile onto the failure modes ----------------
check("an instrumented profile has no gaps",
      LB.advise({"records_turn_latency": True, "has_p95_budget": True,
                 "separates_ttft_decode": True, "pins_concurrency": True,
                 "measures_enough_turns": True})["findings"] == [])
gaps = LB.advise({})
check("an uninstrumented harness is told what it lacks",
      any(f["kind"] == "no-latency-trace" for f in gaps["findings"])
      and any(f["kind"] == "no-budget" for f in gaps["findings"]), gaps)

# ---- 6. the CLI route exists and is classified as a round group -------------
from longrun.core import forge  # noqa: E402

ap = forge._build_parser()
sub = next(a for a in ap._actions if hasattr(a, "choices") and a.choices)
check("forge.py exposes a latency-budget group", "latency-budget" in sub.choices)
lb_cmd = sub.choices["latency-budget"].get_default("fn") if "latency-budget" in sub.choices else None
check("the latency-budget handler is a round group `cmd_harness` will list",
      lb_cmd is not None
      and (getattr(lb_cmd, "__doc__", "") or "").strip().startswith("Round "))
acts = ([a.choices for a in sub.choices["latency-budget"]._actions
         if getattr(a, "choices", None)] or [()])[0]
check("the group reaches stats/budget/saturation/advise",
      {"stats", "budget", "saturation", "advise"} <= set(acts), acts)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
