#!/usr/bin/env python3
"""3e16768ea6a6 — failure layer classifies harness loop graph while keeping the four cause buckets

WHY: `runmetrics.classify_cause` buckets a failed run into `provider | budget |
model | harness` (model/runmetrics.py:45). The reference taxonomy splits failure
DIAGNOSIS into the three engineering layers a fix is made in — HARNESS (the
infrastructure/subsystem), LOOP (the model's own turn in the loop), GRAPH (the
orchestration topology) — so "the model drifted" (loop) must stop sharing one
bucket with "the topology is wrong" (graph). This pin proves the roll-up is
ADDITIVE: `classify_layer` maps the existing cause onto a layer, a graph-only
signal is recognised from the stop reason / code, and `finish()` records the
layer next to the cause. The four legacy buckets are unchanged.

Deterministic: temp dirs, no model, no network.
Run: python3 tests/acceptance/3e16768ea6a6_failure_layer_classifies_harness_loop_graph_while_keeping_the_four_cause_buckets.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-layer-")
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


# ------------------------------------------- A: the 4 buckets are unchanged --
cc = runmetrics.classify_cause
check("A1 provider still provider",
      cc("failed", None, "HTTP 503 from provider") == "provider")
check("A2 budget still budget", cc("stopped", "budget") == "budget")
check("A3 model still model", cc("error", "empty_reply") == "model")
check("A4 the residual is still harness",
      cc("error", "weird-stop", "an unexplained failure") == "harness")

# ------------------------------------------- B: the layer roll-up ------------
check("B1 classify_layer exists", hasattr(runmetrics, "classify_layer"))
cl = runmetrics.classify_layer
check("B2 provider cause -> harness layer", cl(cause="provider") == "harness")
check("B3 budget cause -> harness layer", cl(cause="budget") == "harness")
check("B4 model cause -> loop layer", cl(cause="model") == "loop")
check("B5 residual harness cause -> loop layer", cl(cause="harness") == "loop")
check("B6 no cause -> no layer", cl(cause=None) is None)

# ------------------------------------------- C: a graph-only signal ----------
check("C1 a cycle stop -> graph",
      cl(cause="harness", stop_reason="cycle") == "graph")
check("C2 a graph code -> graph",
      cl(cause="harness", code="graph.cycle") == "graph")
check("C3 a plan topology code -> graph",
      cl(cause="harness", code="plan.topology") == "graph")
check("C4 a clean run -> no layer", cl(cause=None, stop_reason="goal_reached") is None)
check("C5 an external_harness stop -> harness layer",
      cl(cause="harness", stop_reason="external_harness") == "harness")
check("C6 an external_harness stop derives harness even without a cause",
      cl(outcome="failed", stop_reason="external_harness", error="boom") == "harness")

# ------------------------------------------- D: finish() records the layer ---
runmetrics.start("L1", model="m")
rec1 = runmetrics.finish("L1", outcome="error", error="HTTP 503 from provider")
check("D1 provider error records harness layer",
      rec1.get("failure_layer") == "harness", rec1)
runmetrics.start("L2", model="m")
rec2 = runmetrics.finish("L2", outcome="done", stop_reason="goal_reached")
check("D2 a clean run records no layer", rec2.get("failure_layer") is None, rec2)
runmetrics.start("L3", model="m")
rec3 = runmetrics.finish("L3", outcome="error", stop_reason="cycle",
                         code="graph.cycle")
check("D3 a graph stop records graph layer",
      rec3.get("failure_layer") == "graph", rec3)

# ------------------------------------------- E: the aggregate carries layers --
agg = runmetrics.aggregate([rec1, rec2, rec3])
check("E1 aggregate exposes failure_layers",
      agg.get("failure_layers") == {"harness": 1, "graph": 1}, agg)

print("TOTAL %d/%d" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
