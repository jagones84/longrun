#!/usr/bin/env python3
"""a5964c3237bd — the token efficiency checker prices the four SoL-Pi mechanisms that cut recorded token traffic and API cost

Source: arXiv:2609.20519 (SoL-Pi: Recursively Scaling Auto-Research Loops for
Efficient Agent Harness, 2026-09-17, NVIDIA), newly searched for the 2026-12-26
auto-scheduled harness update. The target measures no per-mechanism token
efficiency. `harness/checks/token_efficiency.py` is the pure, report-only half:
a caller-supplied record of before/after token counts per mechanism in, a
deterministic reduction verdict out, reached through
`python3 forge.py token-efficiency <action> FILE.json`.

This pin fixes the contract:

  1. `FORMAT` is the group's result-format string; every verdict carries it;
  2. `MECHANISMS` names the four SoL-Pi mechanisms and the stage each spans;
  3. `reduction` reports per-mechanism saved tokens / % cut and the totals;
  4. an unknown mechanism key is reported `unmapped`, never guessed;
  5. `saving` prices the token cut from a per-1k rate and says its assumption;
  6. an empty record is `insufficient-data`, never a silent green;
  7. `advise` names every mechanism a harness profile is missing;
  8. the CLI route exists and `cmd_harness` classifies the group as a round.

Anti-vacuity: `reduction` is exercised on an empty record and a single mechanism.

Deterministic: no server, no model, no network.
Run: python3 tests/acceptance/a5964c3237bd_the_token_efficiency_checker_prices_the_four_sol_pi_mechanisms_that_cut_recorded_token_traffic_and_api_cost.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-188-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_tmp, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")
os.makedirs(os.environ["LONGRUN_CONFIG_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.harness.checks import token_efficiency as TE  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


def near(a, b):
    return isinstance(a, (int, float)) and abs(a - b) < 1e-6


MECHS = {
    "action_fusion": {"before_tokens": 1000, "after_tokens": 700},
    "observation_pack": {"before_tokens": 500, "after_tokens": 400},
}

# ---- 0. anti-vacuity --------------------------------------------------------
check("self-test: reduction of an empty record is insufficient-data",
      TE.reduction({})["verdict"] == "insufficient-data")
check("self-test: a single mechanism reduces on its own",
      TE.reduction({"mechanisms": {"action_fusion":
                                   {"before_tokens": 100, "after_tokens": 50}}})["saved_tokens"] == 50.0)

# ---- 1. contract ------------------------------------------------------------
check("FORMAT is a non-empty result-format string",
      isinstance(TE.FORMAT, str) and TE.FORMAT.strip() != "")
check("the four SoL-Pi mechanisms are named with their stage",
      {m[0] for m in TE.MECHANISMS} == {"action_fusion", "observation_pack",
                                        "online_context_compact", "evidence_preserving_reducer"}
      and all(m[1] and m[2] for m in TE.MECHANISMS))

# ---- 2. the reduction -------------------------------------------------------
red = TE.reduction({"mechanisms": MECHS})
check("reduction reports the combined totals",
      near(red["before_tokens"], 1500.0) and near(red["after_tokens"], 1100.0)
      and near(red["saved_tokens"], 400.0), red)
check("reduction reports the % cut and the verdict",
      near(red["saving_pct"], round(100.0 * 400 / 1500, 3)) and red["verdict"] == "reduced", red)
check("reduction carries the module FORMAT and names each mechanism",
      red["format"] == TE.FORMAT
      and any(r["name"] == "Action Fusion" for r in red["rows"]), red)
check("an unknown mechanism key is unmapped, not guessed",
      TE.reduction({"mechanisms": {"not_a_mechanism":
                                   {"before_tokens": 10, "after_tokens": 1}}})["unmapped"] == 1)

# ---- 3. the saving ----------------------------------------------------------
sav = TE.saving({"mechanisms": MECHS, "cost_per_1k": 0.002})
check("saving prices the token cut from the per-1k rate",
      near(sav["cost_saved"], 400.0 / 1000.0 * 0.002) and sav["verdict"] == "cheaper", sav)
check("saving carries its assumption",
      "billed" in sav["assumption"])
check("saving without a rate is insufficient-data",
      TE.saving({"mechanisms": MECHS})["verdict"] == "insufficient-data")

# ---- 4. advise names every missing mechanism --------------------------------
all_four = {k: True for k in ("action_fusion", "observation_pack",
                              "online_context_compact", "evidence_preserving_reducer")}
check("a harness with all four mechanisms has no gaps", TE.advise(all_four)["findings"] == [])
gaps = TE.advise({})
check("a harness with none is told all four",
      len(gaps["findings"]) == 4
      and any(f["kind"] == "missing-action_fusion" for f in gaps["findings"]), gaps)

# ---- 4b. non-finite / negative token counts and rates are rejected ----------
import math as _math
_inf = _math.inf
_bad = TE.reduction({"mechanisms": {"action_fusion": {"before_tokens": _inf, "after_tokens": 10},
                                   "observation_pack": {"before_tokens": 100, "after_tokens": -5},
                                   "online_context_compact": {"before_tokens": "inf", "after_tokens": 1}}})
check("inf/negative token counts yield no reading (insufficient-data)",
      _bad["verdict"] == "insufficient-data" and _bad["rows"] == [], _bad)
_mixed = TE.reduction({"mechanisms": {"action_fusion": {"before_tokens": 1000, "after_tokens": 500},
                                     "observation_pack": {"before_tokens": _inf, "after_tokens": 1}}})
check("a valid mechanism still reduces when a sibling reading is inf",
      _mixed["verdict"] == "reduced" and _mixed["before_tokens"] == 1000, _mixed)
_good = {"mechanisms": {"action_fusion": {"before_tokens": 1000, "after_tokens": 500}}}
check("saving with an inf/negative cost_per_1k is insufficient-data",
      TE.saving({**_good, "cost_per_1k": _inf})["verdict"] == "insufficient-data"
      and TE.saving({**_good, "cost_per_1k": -2})["verdict"] == "insufficient-data")

# ---- 5. the CLI route exists and is classified as a round group -------------
from longrun.core import forge  # noqa: E402

ap = forge._build_parser()
sub = next(a for a in ap._actions if hasattr(a, "choices") and a.choices)
check("forge.py exposes a token-efficiency group", "token-efficiency" in sub.choices)
te_cmd = sub.choices["token-efficiency"].get_default("fn") if "token-efficiency" in sub.choices else None
check("the token-efficiency handler is a round group `cmd_harness` will list",
      te_cmd is not None
      and (getattr(te_cmd, "__doc__", "") or "").strip().startswith("Round "))
acts = ([a.choices for a in sub.choices["token-efficiency"]._actions
         if getattr(a, "choices", None)] or [()])[0]
check("the group reaches reduction/saving/advise",
      {"reduction", "saving", "advise"} <= set(acts), acts)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
