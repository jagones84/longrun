#!/usr/bin/env python3
"""ae1d1c49b8d5 — the determinism checker reports a Determinism Index and Reproducibility Rate.

Source: arXiv:2608.26197, "Harness Engineering for Predictable Agentic Systems"
(round 181). Before this row the target shipped a finite-state control
(`plan/procedure.py`) but measured none of its own run-to-run determinism, so it
could not tell whether its control layer helped. `harness/checks/determinism.py`
is the pure, report-only checker that turns that into a number, reached through
`python3 forge.py determinism <action> FILE.json`.

This pin fixes the contract:

  1. `FORMAT` is the group's result-format string; every verdict carries it;
  2. the four axes are exactly plan/tool/state/output, each in [0, 1];
  3. an identical replay is fully deterministic (DI = 1.0, rate = 1.0);
  4. a fully divergent replay scores the modal fraction on every axis;
  5. the Reproducibility Rate is STRICT — a whole-trace match — so it is lower
     than any single axis that still agrees;
  6. a run that never recorded an axis cannot agree with one that did;
  7. a missing/one-run/empty record is reported, not silently scored;
  8. the CLI route exists and `cmd_harness` classifies the group as a round.

Anti-vacuity: a unit-range helper is exercised on a value outside [0, 1].

Deterministic: no server, no model, no network.
Run: python3 tests/acceptance/ae1d1c49b8d5_the_determinism_checker_computes_a_determinism_index_and_reproducibility_rate_from_a_replayed_run_record.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-1290-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_tmp, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")
os.makedirs(os.environ["LONGRUN_CONFIG_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.harness.checks import determinism as DET  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


def in_unit(x):
    return isinstance(x, (int, float)) and 0.0 <= x <= 1.0


# ---- 0. anti-vacuity --------------------------------------------------------
check("self-test: a value outside [0, 1] is rejected", in_unit(1.5) is False)
check("self-test: a value inside [0, 1] passes", in_unit(0.5) is True)

# ---- 1. contract ------------------------------------------------------------
check("FORMAT is a non-empty result-format string",
      isinstance(DET.FORMAT, str) and DET.FORMAT.strip() != "")
check("the four axes are exactly plan/tool/state/output",
      DET.AXES == ("plan_stability", "tool_path_consistency",
                   "state_transition_stability", "output_consistency"), DET.AXES)

SAME = {"plan": ["read", "edit", "test"], "tools": ["read", "edit", "run"],
        "states": ["open", "editing", "done"], "output": "tests pass"}
ALL_SAME = {"runs": [SAME, SAME, SAME]}
ok = DET.index(ALL_SAME)
check("an identical replay is fully deterministic",
      ok["determinism_index"] == 1.0 and ok["reproducibility_rate"] == 1.0
      and all(v == 1.0 for v in ok["axes"].values()), ok)
check("every index verdict carries the module's FORMAT", ok["format"] == DET.FORMAT)
check("every axis carries the module's FORMAT",
      all(DET.plan_stability(ALL_SAME)["format"] == DET.FORMAT
          for _ in (0,)) and DET.reproducibility(ALL_SAME)["format"] == DET.FORMAT)

# ---- 2. a fully divergent replay scores the modal fraction ------------------
DIVERGENT = {"runs": [
    {"plan": ["a"], "tools": ["x"], "states": [1], "output": "o1"},
    {"plan": ["b"], "tools": ["y"], "states": [2], "output": "o2"},
    {"plan": ["c"], "tools": ["z"], "states": [3], "output": "o3"},
    {"plan": ["d"], "tools": ["w"], "states": [4], "output": "o4"},
]}
div = DET.index(DIVERGENT)
check("a divergent replay scores the modal fraction on every axis",
      div["determinism_index"] == 0.25
      and all(v == 0.25 for v in div["axes"].values()), div)
check("a divergent replay has a reproducibility rate of the modal fraction",
      div["reproducibility_rate"] == 0.25, div["reproducibility_rate"])
check("the index and rate stay inside [0, 1]",
      in_unit(div["determinism_index"]) and in_unit(div["reproducibility_rate"]))

# ---- 3. the rate is strict: a whole-trace match, not a per-axis one ---------
STRICT = {"runs": [
    {"plan": ["read"], "tools": ["x"], "states": [1], "output": "o1"},
    {"plan": ["read"], "tools": ["x"], "states": [1], "output": "o2"},
]}
check("an axis that still agrees scores 1.0",
      DET.plan_stability(STRICT)["score"] == 1.0
      and DET.tool_path_consistency(STRICT)["score"] == 1.0)
check("a differing field scores its own agreeing fraction",
      DET.output_consistency(STRICT)["score"] == 0.5, DET.output_consistency(STRICT))
strict = DET.index(STRICT)
check("the strict rate is below an axis that still agrees",
      strict["reproducibility_rate"] == 0.5
      and strict["reproducibility_rate"] < strict["axes"]["plan_stability"], strict)

# ---- 4. a run missing an axis cannot agree with one that has it -------------
MISSING = {"runs": [
    {"plan": ["a"], "tools": ["x"], "output": "o"},
    {"plan": ["a"], "tools": ["x"], "output": "o"},
]}
ms = DET.state_transition_stability(MISSING)
check("an axis no run records scores zero and says so",
      ms["score"] == 0.0 and any(f["kind"] == "axis-missing"
                                 for f in ms["findings"]), ms)

# ---- 5. degenerate records are reported, not silently scored ----------------
single = DET.index({"runs": [SAME]})
check("a one-run record reports the single-run caveat",
      any(f["kind"] == "single-run" for f in single["findings"]), single)
empty = DET.index({})
check("an empty record scores zero and reports it",
      empty["determinism_index"] == 0.0
      and any(f["kind"] == "no-runs" for f in empty["findings"]), empty)
check("an empty record has a zero reproducibility rate",
      DET.reproducibility({})["rate"] == 0.0
      and any(f["kind"] == "no-runs" for f in DET.reproducibility({})["findings"]))

# ---- 6. advise maps a harness profile onto the paper's failure modes --------
FULL = {"pins_serving_context": True, "records_plan": True, "records_tool_path": True,
        "records_states": True, "records_output": True,
        "uses_finite_state_control": True, "compares_before_after": True}
check("a fully instrumented profile has no gaps", DET.advise(FULL)["findings"] == [])
gaps = DET.advise({})
check("an uninstrumented harness is told which traces it lacks",
      any(f["kind"] == "no-plan-trace" for f in gaps["findings"])
      and any(f["kind"] == "unpinned-context" for f in gaps["findings"]), gaps)

# ---- 7. the CLI route exists and is classified as a round group -------------
from longrun.core import forge  # noqa: E402

ap = forge._build_parser()
sub = next(a for a in ap._actions if hasattr(a, "choices") and a.choices)
check("forge.py exposes a determinism group",
      "determinism" in sub.choices)
det_cmd = sub.choices["determinism"].get_default("fn") if "determinism" in sub.choices else None
check("the determinism handler is a round group `cmd_harness` will list",
      det_cmd is not None
      and (getattr(det_cmd, "__doc__", "") or "").strip().startswith("Round "))
check("the determinism group reaches the checker's index action",
      "index" in ([a.choices for a in sub.choices["determinism"]._actions
                   if getattr(a, "choices", None)] or [()])[0])

print("\n%d/%d checks passed" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
