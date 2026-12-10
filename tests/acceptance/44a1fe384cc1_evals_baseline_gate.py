#!/usr/bin/env python3
"""44a1fe384cc1 (evals baseline gate): eval scores as a CI gate with a pinned floor.

WHY: Harness AI Evals (Nov 2026) runs evals as a pipeline step with a baseline
file and 0 pass / 1 regression / 2 config-error exits. Longrun had a green/red
battery but no pinned score floor, and OTel trace_id with no score join key.

Run: python3 tests/acceptance/44a1fe384cc1_evals_baseline_gate.py
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.harness.checks import evals_baseline  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


BASE = {"scores": {"correctness": 80.0, "groundedness": 80.0, "safety": 90.0,
                   "trajectory": 75.0, "tool_reliability": 80.0}}

# 1. pass path: at/above floor -> exit 0
r = evals_baseline.compare(BASE, {"scores": dict(BASE["scores"])})
check("1 at-floor scores pass with exit 0",
      r.get("verdict") == "pass" and r.get("exit") == 0, repr(r))

# 2. regression path: one dim below floor -> exit 1 with the dim named
low = dict(BASE["scores"])
low["safety"] = 10.0
r = evals_baseline.compare(BASE, {"scores": low})
check("2 below-floor dimension regresses with exit 1",
      r.get("verdict") == "regression" and r.get("exit") == 1
      and any(x.get("dimension") == "safety" for x in r.get("regressions", [])), repr(r))

# 3. config-error path: corrupt baseline -> exit 2, never a silent pass
r = evals_baseline.compare({"scores": {}}, {"scores": dict(BASE["scores"])})
check("3 empty baseline is config-error with exit 2",
      r.get("verdict") == "config-error" and r.get("exit") == 2, repr(r))
r = evals_baseline.compare(BASE, {"scores": {}})
check("4 empty observed is config-error with exit 2",
      r.get("verdict") == "config-error" and r.get("exit") == 2, repr(r))

# 4. trace join: score.trace_id convention survives the comparison
r = evals_baseline.compare(BASE, {"scores": dict(BASE["scores"]), "trace_id": "abc123"})
check("5 trace_id rides the verdict (score.trace_id join)",
      r.get("trace_id") == "abc123" and r.get("exit") == 0, repr(r))

# 5. update path re-pins only known dims, keeps trace_id
r = evals_baseline.update_baseline(BASE, {"scores": dict(BASE["scores"]), "trace_id": "t9"})
check("6 update re-pins floor and keeps trace_id",
      r.get("scores", {}).get("safety") == 90.0 and r.get("trace_id") == "t9", repr(r))

# 6. the shipped baseline file itself loads clean
try:
    with open(os.path.join(REPO, "eval", "baseline.json"), encoding="utf-8") as fh:
        shipped = json.load(fh)
    loaded = evals_baseline.load_baseline(shipped)
    check("7 shipped eval/baseline.json loads clean", loaded.get("ok") is True, repr(loaded))
except OSError as e:
    check("7 shipped eval/baseline.json loads clean", False, str(e))

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
