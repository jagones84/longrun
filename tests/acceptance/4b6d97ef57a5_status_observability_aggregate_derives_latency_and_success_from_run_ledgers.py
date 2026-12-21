#!/usr/bin/env python3
"""4b6d97ef57a5 — status observability aggregate derives latency and success from run ledgers

WHY: the Instagram-schema gap audit (2026-12-21, row #9) found every
observability piece present but scattered — per-run `duration_s`/`outcome`/
`failure_cause` ledgers (`model/runmetrics.py`), OTel traces, per-run derived
metrics, the costs surface — while `/api/status` carried only GPU/memory
telemetry: no aggregate latency and no run-quality number in the one status
surface. The aggregate must DERIVE from the existing ledgers (their owner),
never store a second truth and never invent a number:

  * only FINISHED records count (a `running` record is not a result);
  * success = a finished record whose `failure_cause` is None (the ledger's
    own classification, written by `finish()`); a record missing the field
    is classified on the spot with the same `classify_cause`;
  * latency aggregates only over records that carry a numeric `duration_s`;
  * empty input -> counts 0 and rates/durations None, never fake zeros;
  * `status_payload()` exposes the block additively as `observability`
    and never raises because of it.

Deterministic: temp dirs, ledger rows written directly, no model, no network.
Run: python3 tests/acceptance/4b6d97ef57a5_status_observability_aggregate_derives_latency_and_success_from_run_ledgers.py
"""
import json
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-obs-")
os.environ["LONGRUN_RUNS_DIR"] = os.path.join(_tmp, "runs")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(_tmp, "data")
os.makedirs(os.environ["LONGRUN_RUNS_DIR"], exist_ok=True)

sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.model import runmetrics  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + (((" :: " + str(detail)) if detail and not ok else "")))


# ------------------------------------------- A: the pure aggregate ---------
records = [
    {"key": "a", "outcome": "done", "ended": 100.0, "duration_s": 10.0,
     "failure_cause": None},
    {"key": "b", "outcome": "done", "ended": 200.0, "duration_s": 20.0,
     "failure_cause": None},
    {"key": "c", "outcome": "error", "ended": 300.0, "duration_s": 30.0,
     "failure_cause": "provider"},
    {"key": "d", "outcome": "running", "ended": None, "duration_s": None,
     "failure_cause": None},
    {"key": "e", "outcome": "done", "ended": 400.0, "duration_s": None,
     "failure_cause": None},
]
agg = runmetrics.aggregate(records)
check("A1 finished excludes running", agg["runs"] == 4, agg)
check("A2 successes counted", agg["successes"] == 3, agg)
check("A3 success rate", agg["success_rate"] == 0.75, agg)
check("A4 duration mean over numeric only", agg["duration_mean_s"] == 20.0, agg)
check("A5 duration median", agg["duration_median_s"] == 20.0, agg)
check("A6 failure causes", agg["failure_causes"] == {"provider": 1}, agg)

# A record without the stored classification is classified with the owner's
# own classifier: a clean `done` is a success, a budget stop is not.
legacy = [
    {"key": "x", "outcome": "done", "ended": 1.0, "duration_s": 5.0},
    {"key": "y", "outcome": "stopped", "stop_reason": "budget", "ended": 2.0,
     "duration_s": 7.0},
]
agg2 = runmetrics.aggregate(legacy)
check("A7 legacy success classified", agg2["successes"] == 1, agg2)
check("A8 legacy failure cause derived", agg2["failure_causes"] == {"budget": 1},
      agg2)

# ------------------------------------------- B: empty is honest ------------
empty = runmetrics.aggregate([])
check("B1 empty runs", empty["runs"] == 0, empty)
check("B2 empty rate is None", empty["success_rate"] is None, empty)
check("B3 empty durations are None",
      empty["duration_mean_s"] is None and empty["duration_median_s"] is None,
      empty)

# ------------------------------------------- C: reads the real ledgers -----
runmetrics.start("k1", model="m")
runmetrics.finish("k1", outcome="done", duration_s=12.0)
runmetrics.start("k2", model="m")
runmetrics.finish("k2", outcome="error", error="HTTP 503 from provider",
                  duration_s=8.0)
live = runmetrics.observability()
check("C1 observability reads ledgers", live["runs"] == 2, live)
check("C2 observability success rate", live["success_rate"] == 0.5, live)
check("C3 observability mean", live["duration_mean_s"] == 10.0, live)

# ------------------------------------------- D: the status surface ---------
from longrun.core import httpapi  # noqa: E402

payload = httpapi.status_payload()
check("D1 status carries observability", "observability" in payload, 
      sorted(payload.keys()))
obs = payload.get("observability") or {}
check("D2 status observability shape",
      obs.get("runs") == 2 and obs.get("success_rate") == 0.5, obs)

print("TOTAL %d/%d" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
