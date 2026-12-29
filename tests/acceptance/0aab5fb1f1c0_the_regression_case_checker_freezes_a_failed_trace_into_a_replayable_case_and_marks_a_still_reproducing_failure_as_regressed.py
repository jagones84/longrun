#!/usr/bin/env python3
"""0aab5fb1f1c0 — the regression case checker freezes a failed trace into a replayable case and marks a still reproducing failure as regressed

Source: agent-observability methodology (freeze failed traces into replayable
regression cases so a defect can never silently return) and Harness AgentTrace
(2026: an eval must diff the whole trajectory, not the final answer alone),
searched for the 2026-12-29 auto-scheduled harness update. Longrun buckets eval
failures (`harness/checks/eval_failures.py`) and reruns the failed subset, but
nothing turns ONE observed failure into a frozen, replayable case.
`harness/checks/regression_case.py` is that pure, report-only loop, reached
through `python3 forge.py regression-case <action> FILE.json`.

This pin fixes the contract:

  1. `FORMAT` is the group's result-format string; every verdict carries it;
  2. `freeze` refuses a PASSING run (`not-a-failure`, no case) — a regression
     case is born only from a failure — and from a failed run keeps the goal,
     the steps up to the failing step and a failure signature;
  3. `replay` is `pass` when the defect no longer reproduces, `regress` on the
     SAME signature and `changed` on a DIFFERENT one (a stale pin);
  4. `suite` is `held` only when nothing regresses; a `regress` makes it
     `regressed` and a `changed` makes it `stale`;
  5. an empty suite is flagged, never a silent green;
  6. `advise` maps a harness profile onto the loop it lacks;
  7. the CLI group exists and reaches freeze/replay/suite/advise.

Anti-vacuity: a passing run and an empty suite are both exercised.

Deterministic: no server, no model, no runner.
Run: python3 tests/acceptance/0aab5fb1f1c0_the_regression_case_checker_freezes_a_failed_trace_into_a_replayable_case_and_marks_a_still_reproducing_failure_as_regressed.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-195-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_tmp, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")
os.makedirs(os.environ["LONGRUN_CONFIG_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.harness.checks import regression_case as RC  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


RUN = {"id": "R1", "goal": "fix the parser",
       "status": "failed",
       "steps": [{"tool": "read_file"}, {"tool": "run_tests",
                                         "error": {"kind": "assertion_error"}}]}

# ---- 0. anti-vacuity --------------------------------------------------------
check("self-test: a PASSING run is never frozen",
      RC.freeze({"status": "passed"})["verdict"] == "not-a-failure")
check("self-test: an empty suite is flagged, never green",
      RC.suite([])["verdict"] == "empty")

# ---- 1. contract ------------------------------------------------------------
check("FORMAT is a non-empty result-format string",
      isinstance(RC.FORMAT, str) and RC.FORMAT.strip() != "")

# ---- 2. freeze --------------------------------------------------------------
frozen = RC.freeze(RUN)
case = frozen["case"]
check("a failed run freezes to a case carrying its goal and signature",
      frozen["verdict"] == "frozen" and frozen["format"] == RC.FORMAT
      and case["case_id"] == "R1" and case["goal"] == "fix the parser"
      and case["signature"]["tool"] == "run_tests"
      and case["signature"]["error_kind"] == "assertion_error", case)
check("the case keeps the steps up to and including the failing step",
      case["step_count"] == 2 and case["replay_steps"][-1]["tool"] == "run_tests")
check("freeze of a passing run yields no case",
      RC.freeze({"status": "passed"})["case"] is None)

# ---- 3. replay --------------------------------------------------------------
check("a defect that no longer reproduces replays as pass",
      RC.replay(case, {"status": "passed"})["verdict"] == "pass")
check("the SAME failure replays as regress",
      RC.replay(case, {"status": "failed",
                       "steps": [{}, {"tool": "run_tests",
                                      "error": {"kind": "assertion_error"}}]})["verdict"]
      == "regress")
changed = RC.replay(case, {"status": "failed",
                           "steps": [{}, {"tool": "run_tests",
                                          "error": {"kind": "timeout"}}]})
check("a DIFFERENT failure replays as changed (a stale pin)",
      changed["verdict"] == "changed" and changed["expected_kind"] == "assertion_error"
      and changed["observed_kind"] == "timeout", changed)
check("replay carries the module FORMAT",
      RC.replay(case, {"status": "passed"})["format"] == RC.FORMAT)

# ---- 4. suite ---------------------------------------------------------------
held = RC.suite([{"case_id": "a", "verdict": "pass"}, {"case_id": "b", "verdict": "pass"}])
check("a suite with no regressions holds",
      held["verdict"] == "held" and held["counts"]["pass"] == 2, held)
regress = RC.suite([{"case_id": "a", "verdict": "pass"}, {"case_id": "b", "verdict": "regress"}])
check("a still-reproducing failure makes the suite regressed",
      regress["verdict"] == "regressed"
      and any(f["kind"] == "regressed" for f in regress["findings"]), regress)
stale = RC.suite([{"case_id": "a", "verdict": "changed"}])
check("a changed case makes the suite stale",
      stale["verdict"] == "stale" and stale["format"] == RC.FORMAT, stale)

# ---- 5. advise --------------------------------------------------------------
gaps = RC.advise({})
check("an unfrozen-failure harness is told what it lacks",
      any(f["kind"] == "no-freeze" for f in gaps["findings"])
      and any(f["kind"] == "no-replay-gate" for f in gaps["findings"]), gaps)
ready = RC.advise({"captures_trajectories": True, "freezes_failures": True,
                   "replays_in_ci": True, "compares_signature": True,
                   "never_freezes_pass": True, "refreshes_stale": True})
check("a closed-loop harness has no gaps",
      ready["findings"] == [] and ready["format"] == RC.FORMAT, ready)

# ---- 6. the CLI route exists and is a round group ---------------------------
from longrun.core import forge  # noqa: E402

ap = forge._build_parser()
sub = next(a for a in ap._actions if hasattr(a, "choices") and a.choices)
check("forge.py exposes a regression-case group", "regression-case" in sub.choices)
rc_cmd = (sub.choices["regression-case"].get_default("fn")
          if "regression-case" in sub.choices else None)
check("the regression-case handler is a round group `harness` will list",
      rc_cmd is not None
      and (getattr(rc_cmd, "__doc__", "") or "").strip().startswith("Round "))
acts = ([a.choices for a in sub.choices["regression-case"]._actions
         if getattr(a, "choices", None)] or [()])[0]
check("the group reaches freeze/replay/suite/advise",
      {"freeze", "replay", "suite", "advise"} <= set(acts), acts)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
