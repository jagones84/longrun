#!/usr/bin/env python3
"""d6134c4ae952 — the evolution efficacy checker measures per-edit before/after deltas, a regression list and a net verdict

Source: the carried gap `G-01` (2026-12-22 frontier, re-checked 2026-12-25).
The self-evolution evaluators (`harness_evolution`, `harness_update_gate`,
`experiment_ledger`) *judge* a candidate edit but never report the observed
effect of an edit that LANDED. `harness/checks/evolution_efficacy.py` is the
pure, report-only half: a caller-supplied record of edits, each with a `before`
and an `after` score on the SAME held-out set, in; per-edit deltas and a verdict
out, reached through `python3 forge.py evolution-efficacy <action> FILE.json`.

This pin fixes the contract:

  1. `FORMAT` is the group's result-format string; every verdict carries it;
  2. `delta` is `after - before`, and None when either side is unmeasured;
  3. a bool or a non-number is NOT a score (never a silent zero);
  4. `efficacy` splits improved / regressed / flat / unmeasured and nets them;
  5. a net of zero is `neutral`; above is `net-positive`, below `net-negative`;
  6. no measured edit is `insufficient-data`, never a silent green;
  7. a regression is named, not averaged away;
  8. `regression` lists only the edits that went backwards, worst first;
  9. the CLI route exists and `cmd_harness` classifies the group as a round.

Anti-vacuity: `delta` is exercised on a bool (not a score) and on a missing side.

Deterministic: no server, no model, no network.
Run: python3 tests/acceptance/d6134c4ae952_the_evolution_efficacy_checker_measures_per_edit_before_after_deltas_a_regression_list_and_a_net_verdict.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-1292-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_tmp, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")
os.makedirs(os.environ["LONGRUN_CONFIG_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.harness.checks import evolution_efficacy as EE  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


RECORD = {"set": "heldout-v1", "edits": [
    {"id": "e1", "metric": "pass", "before": 0.5, "after": 0.7},
    {"id": "e2", "metric": "pass", "before": 0.8, "after": 0.6},
    {"id": "e3", "metric": "pass", "before": 0.5, "after": 0.5},
    {"id": "e4", "metric": "pass", "before": None, "after": 0.9},
]}

# ---- 0. anti-vacuity --------------------------------------------------------
check("self-test: a bool is not a score", EE.delta(True, 5) is None)
check("self-test: a missing side is not a score", EE.delta(None, 5) is None)

# ---- 1. contract ------------------------------------------------------------
check("FORMAT is a non-empty result-format string",
      isinstance(EE.FORMAT, str) and EE.FORMAT.strip() != "")
check("delta is after - before", EE.delta(10, 15) == 5.0 and EE.delta(15, 10) == -5.0)

# ---- 2. the efficacy split --------------------------------------------------
ok = EE.efficacy(RECORD)
check("efficacy carries the module FORMAT", ok["format"] == EE.FORMAT)
check("efficacy reports the set it compared on", ok["set"] == "heldout-v1")
check("efficacy splits improved/regressed/flat/unmeasured",
      (ok["improved"], ok["regressed"], ok["flat"], ok["unmeasured"]) == (1, 1, 1, 1), ok)
check("efficacy counts only the measured edits",
      ok["measured"] == 3 and ok["net_delta"] == 0.0, ok)
check("an edit that nets to zero is neutral", ok["verdict"] == "neutral", ok["verdict"])
check("a regression is named, not averaged away",
      any(f["kind"] == "regression" for f in ok["findings"]), ok)

# ---- 3. the net verdict -----------------------------------------------------
pos = EE.efficacy({"edits": [{"id": "a", "before": 0.4, "after": 0.6}]})
check("a net gain is net-positive", pos["verdict"] == "net-positive", pos["verdict"])
neg = EE.efficacy({"edits": [{"id": "a", "before": 0.6, "after": 0.4}]})
check("a net loss is net-negative", neg["verdict"] == "net-negative", neg["verdict"])
ins = EE.efficacy({"edits": [{"id": "a", "before": None, "after": None}]})
check("no measured edit is insufficient-data and says why",
      ins["verdict"] == "insufficient-data" and ins["measured"] == 0
      and any(f["kind"] == "no-measured-edit" for f in ins["findings"]), ins)

# ---- 4. the regression list -------------------------------------------------
reg = EE.regression(RECORD)
check("regression lists only the edits that went backwards",
      reg["regressions"] == 1 and reg["edits"][0]["id"] == "e2"
      and reg["edits"][0]["delta"] == -0.2, reg)
reg2 = EE.regression({"edits": [
    {"id": "a", "before": 0.9, "after": 0.5}, {"id": "b", "before": 0.7, "after": 0.6}]})
check("the worst regression comes first",
      [e["id"] for e in reg2["edits"]] == ["a", "b"], reg2)

# ---- 5. advise maps a harness profile onto the failure modes ----------------
check("an instrumented profile has no gaps",
      EE.advise({"records_before_after": True, "pins_task_set": True,
                 "measures_landed_edits": True, "keeps_a_control": True,
                 "reports_regressions": True})["findings"] == [])
gaps = EE.advise({})
check("an unmeasured loop is told what it lacks",
      any(f["kind"] == "no-effect-trace" for f in gaps["findings"])
      and any(f["kind"] == "judges-only" for f in gaps["findings"]), gaps)

# ---- 6. the CLI route exists and is classified as a round group -------------
from longrun.core import forge  # noqa: E402

ap = forge._build_parser()
sub = next(a for a in ap._actions if hasattr(a, "choices") and a.choices)
check("forge.py exposes an evolution-efficacy group", "evolution-efficacy" in sub.choices)
ee_cmd = sub.choices["evolution-efficacy"].get_default("fn") if "evolution-efficacy" in sub.choices else None
check("the evolution-efficacy handler is a round group `cmd_harness` will list",
      ee_cmd is not None
      and (getattr(ee_cmd, "__doc__", "") or "").strip().startswith("Round "))
acts = ([a.choices for a in sub.choices["evolution-efficacy"]._actions
         if getattr(a, "choices", None)] or [()])[0]
check("the group reaches efficacy/regression/advise",
      {"efficacy", "regression", "advise"} <= set(acts), acts)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
