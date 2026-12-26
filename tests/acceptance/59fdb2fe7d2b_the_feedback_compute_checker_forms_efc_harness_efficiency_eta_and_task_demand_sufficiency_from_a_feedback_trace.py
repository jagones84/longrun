#!/usr/bin/env python3
"""59fdb2fe7d2b — the feedback compute checker forms EFC, harness efficiency eta and task-demand sufficiency from a feedback trace

Source: arXiv:2605.29682 (Scaling Laws for Agent Harnesses via Effective Feedback
Compute, 2026-05-28, HIT), newly searched for the 2026-12-26 auto-scheduled
harness update. The target counts tokens and cost but never asks whether the
spend bought feedback that changed a later decision.
`harness/checks/feedback_compute.py` is the pure, report-only half: a
caller-supplied trace of feedback items in, a deterministic coordinate out,
reached through `python3 forge.py feedback-compute <action> FILE.json`.

This pin fixes the contract:

  1. `FORMAT` is the group's result-format string; every verdict carries it;
  2. EFC counts only the feedback items that are informative AND valid AND
     non-redundant AND retained, and reports the per-flag pass counts;
  3. `efficiency` forms `eta = EFC / raw_compute`;
  4. `demand` forms `EFC / task_demand` and reads sufficiency at 1.0;
  5. an empty trace is `insufficient-data`, never a silent green;
  6. a missing raw_compute / task_demand is insufficient-data, not a crash;
  7. `advise` names every feedback signal a harness profile does not record;
  8. the CLI route exists and `cmd_harness` classifies the group as a round.

Anti-vacuity: `score` is exercised on an empty trace and a single full item.

Deterministic: no server, no model, no network.
Run: python3 tests/acceptance/59fdb2fe7d2b_the_feedback_compute_checker_forms_efc_harness_efficiency_eta_and_task_demand_sufficiency_from_a_feedback_trace.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-189-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_tmp, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")
os.makedirs(os.environ["LONGRUN_CONFIG_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.harness.checks import feedback_compute as FC  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


def near(a, b):
    return isinstance(a, (int, float)) and abs(a - b) < 1e-6


FULL = {"informative": True, "valid": True, "non_redundant": True, "retained": True}
PART = {"informative": True, "valid": True, "non_redundant": False, "retained": True}
TRACE = {"feedback": [FULL, PART]}

# ---- 0. anti-vacuity --------------------------------------------------------
check("self-test: score of an empty trace is insufficient-data",
      FC.score({})["verdict"] == "insufficient-data")
check("self-test: a single full item is one EFC",
      FC.score({"feedback": [FULL]})["efc"] == 1)

# ---- 1. contract ------------------------------------------------------------
check("FORMAT is a non-empty result-format string",
      isinstance(FC.FORMAT, str) and FC.FORMAT.strip() != "")
check("the four required flags are declared",
      set(FC.REQUIRED) == {"informative", "valid", "non_redundant", "retained"})

# ---- 2. EFC counts only a four-flag item ------------------------------------
s = FC.score(TRACE)
check("EFC counts only the four-flag item and reports per-flag counts",
      s["efc"] == 1 and s["feedback"] == 2
      and s["by_flag"] == {"informative": 2, "valid": 2, "non_redundant": 1, "retained": 2}, s)
check("score carries the module FORMAT and its verdict",
      s["format"] == FC.FORMAT and s["verdict"] == "sufficient")
check("a trace with no four-flag item has no effective feedback",
      FC.score({"feedback": [PART]})["verdict"] == "no-effective-feedback")

# ---- 3. harness efficiency eta = EFC / Craw ---------------------------------
eff = FC.efficiency({"feedback": [FULL], "raw_compute": 10})
check("efficiency forms eta = EFC / raw_compute",
      near(eff["eta"], 0.1) and eff["verdict"] == "efficient", eff)
check("efficiency carries the module FORMAT",
      eff["format"] == FC.FORMAT)
check("efficiency without raw_compute is insufficient-data",
      FC.efficiency({"feedback": [FULL]})["verdict"] == "insufficient-data")

# ---- 4. task-demand sufficiency EFC / Dtask ---------------------------------
check("a ratio at or above 1.0 is task-sufficient",
      FC.demand({"feedback": [FULL], "task_demand": 1})["verdict"] == "task-sufficient")
starved = FC.demand({"feedback": [FULL], "task_demand": 4})
check("a ratio below 1.0 is task-starved and reports the ratio",
      starved["verdict"] == "task-starved" and near(starved["ratio"], 0.25), starved)
check("demand without task_demand is insufficient-data",
      FC.demand({"feedback": [FULL]})["verdict"] == "insufficient-data")

# ---- 5. advise names every missing feedback signal --------------------------
ready = {k: True for k in ("marks_feedback_informative", "validates_feedback",
                           "dedupes_feedback", "tracks_retention",
                           "measures_raw_compute", "estimates_task_demand")}
check("a feedback-instrumented harness has no gaps", FC.advise(ready)["findings"] == [])
gaps = FC.advise({})
check("a harness with no signals is told what it lacks",
      any(f["kind"] == "no-raw-compute" for f in gaps["findings"])
      and any(f["kind"] == "no-task-demand" for f in gaps["findings"]), gaps)

# ---- 4b. non-finite / negative compute figures are rejected ----------------
import math as _math
_inf = _math.inf
check("efficiency with inf/negative raw_compute is insufficient-data",
      FC.efficiency({**TRACE, "raw_compute": _inf})["verdict"] == "insufficient-data"
      and FC.efficiency({**TRACE, "raw_compute": -10})["verdict"] == "insufficient-data"
      and FC.efficiency({**TRACE, "raw_compute": "inf"})["verdict"] == "insufficient-data")
check("demand with inf/negative task_demand is insufficient-data",
      FC.demand({**TRACE, "task_demand": _inf})["verdict"] == "insufficient-data"
      and FC.demand({**TRACE, "task_demand": -3})["verdict"] == "insufficient-data")
check("efficiency/demand never emit a non-finite ratio",
      FC.efficiency({**TRACE, "raw_compute": _inf})["eta"] is None
      and FC.demand({**TRACE, "task_demand": _inf})["ratio"] is None)

# ---- 6. the CLI route exists and is classified as a round group -------------
from longrun.core import forge  # noqa: E402

ap = forge._build_parser()
sub = next(a for a in ap._actions if hasattr(a, "choices") and a.choices)
check("forge.py exposes a feedback-compute group", "feedback-compute" in sub.choices)
fc_cmd = sub.choices["feedback-compute"].get_default("fn") if "feedback-compute" in sub.choices else None
check("the feedback-compute handler is a round group `cmd_harness` will list",
      fc_cmd is not None
      and (getattr(fc_cmd, "__doc__", "") or "").strip().startswith("Round "))
acts = ([a.choices for a in sub.choices["feedback-compute"]._actions
         if getattr(a, "choices", None)] or [()])[0]
check("the group reaches score/efficiency/demand/advise",
      {"score", "efficiency", "demand", "advise"} <= set(acts), acts)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
