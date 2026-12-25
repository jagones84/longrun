#!/usr/bin/env python3
"""38218b6c5f6c — a model failure mode maps to a harness adaptation and a tier saving.

WHY (arXiv:2607.08938, *Better Harnesses, Smaller Models*): the paper's claim is
that a small model recovers ~90% of a frontier model's task performance at ~4%
of the cost when the HARNESS is adapted to the model's own failure modes — the
adaptation, not a bigger model, is the cheaper lever. Longrun already EMITS those
failure signals (`failed_repeat`, `schema_errors`, `premature_stop`) and already
carries the adaptations, but nothing mapped one to the other NOR priced the
saving. `harness/checks/adaptation.py` is the mapping; this pin is its contract.

It fixes the shape and the arithmetic:
  * a KNOWN mode is mapped to a kind + the adaptation + whether it removes the
    reason to escalate a tier; an UNKNOWN mode is reported `unmapped`, never
    guessed;
  * `saving` counts ONLY the escalation-removing modes: an unmapped failure or a
    mode with no fix contributes nothing to recoverable calls or spend;
  * with a cost pair the saving is `recoverable_calls * (premium - cheap)`;
  * `advise` reports one finding per missing adaptation.

Anti-vacuity: an unknown mode must be `unmapped`, and a full profile must be
silent — so the map cannot pass by mapping everything to everything.

Deterministic: no server, no model, no network.
Run: python3 tests/acceptance/38218b6c5f6c_adaptation_maps_a_model_failure_mode_to_a_harness_adaptation_and_a_tier_saving.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.harness.checks import adaptation  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail and not ok else ""))


# ---- 0. anti-vacuity --------------------------------------------------------
_unknown = adaptation.adapt({"failures": {"totally_unknown_mode": 2}})
check("self-test: an unknown failure mode is reported unmapped",
      _unknown["unmapped"] == 1 and _unknown["rows"][0]["kind"] == "unmapped")
check("self-test: the full adaptation profile is silent",
      adaptation.advise({cap: True for _m, _k, cap, _f, _r, _w in adaptation.ADAPTATIONS})["findings"] == [])

# ---- 1. the format ----------------------------------------------------------
check("the checker declares a non-empty FORMAT",
      isinstance(adaptation.FORMAT, str) and bool(adaptation.FORMAT.strip()))

# ---- 2. adapt: a known mode maps to its adaptation --------------------------
_a = adaptation.adapt({"failures": {"failed_repeat": 12}})
_row = _a["rows"][0]
check("a known mode maps to a kind, an adaptation and an escalation flag",
      _row["kind"] == "loop-trap" and bool(_row["adaptation"]) and _row["removes_escalation"] is True,
      _row)
check("a known mode is counted as mapped", _a["mapped"] == 1 and _a["unmapped"] == 0)
check("an empty record is flagged, not silently green",
      any(f["kind"] == "no-failure-signal" for f in adaptation.adapt({})["findings"]))

# ---- 3. saving: only escalation-removing modes count ------------------------
_s = adaptation.saving({"failures": {"failed_repeat": 12, "schema_errors": 4,
                                     "unknown_mode": 99}, "cheap_cost": 0.001, "premium_cost": 0.05})
check("recoverable calls count only the mapped, escalation-removing failures",
      _s["recoverable_calls"] == 16, _s["recoverable_calls"])
check("the saving is recoverable_calls * (premium - cheap)", _s["net_saved"] == 0.784, _s["net_saved"])
check("the premium spend avoided is recoverable_calls * premium",
      _s["premium_cost_avoided"] == 0.8, _s["premium_cost_avoided"])
check("a positive saving is reported as available", _s["verdict"] == "saving-available")

# ---- 4. saving: the honest empty / missing-input cases ----------------------
check("no observed failure -> no-mapped-failure, nothing to save",
      adaptation.saving({"failures": {}, "cheap_cost": 0.001, "premium_cost": 0.05})["verdict"]
      == "no-mapped-failure")
_missing = adaptation.saving({"failures": {"failed_repeat": 3}})
check("a missing cost pair -> insufficient-data, no invented number",
      _missing["verdict"] == "insufficient-data" and _missing["premium_cost_avoided"] is None,
      _missing)

# ---- 5. advise lists exactly the missing adaptations ------------------------
_adv = adaptation.advise({})
check("an empty harness profile reports every adaptation as missing",
      len(_adv["findings"]) == len(adaptation.ADAPTATIONS), len(_adv["findings"]))

# ---- 6. determinism ---------------------------------------------------------
check("two identical calls agree",
      adaptation.adapt({"failures": {"schema_errors": 1}})
      == adaptation.adapt({"failures": {"schema_errors": 1}}))

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
