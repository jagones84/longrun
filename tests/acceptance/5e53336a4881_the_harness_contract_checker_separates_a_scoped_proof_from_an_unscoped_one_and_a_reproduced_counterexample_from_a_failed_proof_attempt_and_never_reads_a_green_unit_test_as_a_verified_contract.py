#!/usr/bin/env python3
"""5e53336a4881 — the harness-contract checker separates a scoped proof from an unscoped one and a reproduced counterexample from a failed proof attempt, and never reads a green unit test as a verified contract

Source: Kharkov, Erata, Omidvar-Tehrani, Mukherjee, *KiroLean: Lean-Checked
Contracts for Context, Memory, and Tool Use in Agent Harnesses*
(arXiv:2612.33911, 2026-12-21), newly searched for the 2026-12-27
auto-scheduled harness update. Longrun ships executable checks
(`harness/harness_coverage.py`, `plan/verify.py`) but no artifact that records,
per harness property, whether a claim is PROVED-with-assumptions or
REFUTED-with-a-reproduced counterexample — a green battery can hide a contract
never checked. `harness/checks/harness_contract.py` is the pure, report-only
half: a caller-supplied set of contracts in, a deterministic verdict out,
reached through `python3 forge.py harness-contract <action> FILE.json`.

This pin fixes the contract:

  1. `FORMAT` is the group's result-format string; every verdict carries it;
  2. `classify` reads a `proved` status with no stated assumptions as
     `unscoped-proof`, and a `refuted` status with no reproduced counterexample
     as `unconfirmed-refutation` — a failed proof attempt is not a refutation;
  3. `audit` flags both and reads `gaps` while any property is not `proved`;
  4. `coverage` is the fraction of contracts with checkable evidence;
  5. an empty record is `insufficient-data`, never a silent green;
  6. `advise` maps a harness profile onto the contract discipline it lacks;
  7. the CLI route exists and `cmd_harness` classifies the group as a round.

Anti-vacuity: `classify` is exercised on an empty contract and on a bare status.

Deterministic: no server, no model, no sandbox.
Run: python3 tests/acceptance/5e53336a4881_the_harness_contract_checker_separates_a_scoped_proof_from_an_unscoped_one_and_a_reproduced_counterexample_from_a_failed_proof_attempt_and_never_reads_a_green_unit_test_as_a_verified_contract.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-191-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_tmp, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")
os.makedirs(os.environ["LONGRUN_CONFIG_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.harness.checks import harness_contract as HC  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


CONTRACTS = [
    {"id": "scoped", "kind": "ownership", "status": "proved", "assumptions": ["single writer"]},
    {"id": "unscoped", "kind": "persistence", "status": "proved"},
    {"id": "refuted", "kind": "permissions", "status": "refuted", "reproduced": True},
    {"id": "false-ref", "kind": "cancellation", "status": "refuted"},
    {"id": "unproved", "kind": "approval", "status": "unproved"},
    {"id": "untested", "kind": "concurrency", "status": "untested"},
]

# ---- 0. anti-vacuity --------------------------------------------------------
check("self-test: an empty contract is untested",
      HC.classify({}) == "untested")
check("self-test: a bare proved status with no assumptions is unscoped-proof",
      HC.classify({"status": "proved"}) == "unscoped-proof")

# ---- 1. contract ------------------------------------------------------------
check("FORMAT is a non-empty result-format string",
      isinstance(HC.FORMAT, str) and HC.FORMAT.strip() != "")

# ---- 2. classify: proof scope and refutation confirmation ------------------
check("a proved contract with assumptions is proved",
      HC.classify({"status": "proved", "assumptions": ["a"]}) == "proved")
check("a proved contract with no assumptions is unscoped-proof",
      HC.classify({"status": "proved", "assumptions": []}) == "unscoped-proof")
check("a refuted contract with a reproduced counterexample is refuted",
      HC.classify({"status": "refuted", "reproduced": True}) == "refuted")
check("a refuted contract with no reproduction is unconfirmed-refutation",
      HC.classify({"status": "refuted"}) == "unconfirmed-refutation")
check("an unproved status is unproved, anything else is untested",
      HC.classify({"status": "unproved"}) == "unproved"
      and HC.classify({"status": "weird"}) == "untested")

# ---- 3. audit counts and flags the two evidence defects --------------------
a = HC.audit({"contracts": CONTRACTS})
check("audit carries the module FORMAT and counts the contracts",
      a["format"] == HC.FORMAT and a["contracts"] == 6, a)
check("audit counts each evidence class",
      a["proved"] == 1 and a["unscoped_proof"] == 1 and a["refuted"] == 1
      and a["unconfirmed_refutation"] == 1 and a["unproved"] == 1
      and a["untested"] == 1, a)
check("audit flags an unconfirmed refutation and an unscoped proof",
      any(f["kind"] == "unconfirmed-refutation" for f in a["findings"])
      and any(f["kind"] == "unscoped-proof" for f in a["findings"]), a)
check("audit reads gaps while a property is not proved",
      a["verdict"] == "gaps", a)
check("audit reads contracts-verified only when all are proved",
      HC.audit({"contracts": [{"status": "proved", "assumptions": ["a"]},
                              {"status": "proved", "assumptions": ["b"]}]})["verdict"]
      == "contracts-verified")
check("an empty record is insufficient-data with a no-contracts finding",
      HC.audit({})["verdict"] == "insufficient-data"
      and any(f["kind"] == "no-contracts" for f in HC.audit({})["findings"]))

# ---- 4. coverage is the fraction with checkable evidence -------------------
c = HC.coverage({"contracts": CONTRACTS})
check("coverage counts proved+refuted over the total",
      c["contracts"] == 6 and c["evidenced"] == 2
      and abs(c["coverage"] - (2 / 6)) < 1e-4 and c["verdict"] == "partial", c)
check("coverage is covered only when every contract carries evidence",
      HC.coverage({"contracts": [{"status": "proved", "assumptions": ["a"]}]})["verdict"]
      == "covered")
check("coverage of an empty record is insufficient-data",
      HC.coverage({})["verdict"] == "insufficient-data"
      and HC.coverage({})["coverage"] is None)

# ---- 5. advise maps a harness profile onto the discipline it lacks ---------
ready = {k: True for k in ("catalogs_contracts", "states_assumptions",
                           "reproduces_counterexamples", "connects_to_callers",
                           "marks_untested")}
check("a contract-disciplined harness has no gaps", HC.advise(ready)["findings"] == [])
gaps = HC.advise({})
check("an undisciplined harness is told what it lacks",
      any(f["kind"] == "no-assumptions" for f in gaps["findings"])
      and any(f["kind"] == "no-reproduction" for f in gaps["findings"]), gaps)

# ---- 6. the CLI route exists and is classified as a round group ------------
from longrun.core import forge  # noqa: E402

ap = forge._build_parser()
sub = next(x for x in ap._actions if hasattr(x, "choices") and x.choices)
check("forge.py exposes a harness-contract group", "harness-contract" in sub.choices)
cmd = (sub.choices["harness-contract"].get_default("fn")
       if "harness-contract" in sub.choices else None)
check("the harness-contract handler is a round group `cmd_harness` will list",
      cmd is not None
      and (getattr(cmd, "__doc__", "") or "").strip().startswith("Round "))
acts = ([x.choices for x in sub.choices["harness-contract"]._actions
         if getattr(x, "choices", None)] or [()])[0]
check("the group reaches classify/audit/coverage/advise",
      {"classify", "audit", "coverage", "advise"} <= set(acts), acts)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
