#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the counterfactual yields a REPAIR, not only a verdict (HD-1).) — pins wording/structure/call-shape in core, tools; drift reddens it with the behaviour intact
"""8dc2c098dcd0 — the counterfactual yields a REPAIR, not only a verdict (HD-1).

HD-1's step instrument (`f325adfd01e8`) answers WHETHER one fact moved the
observation. The named residual of the row (`2026-11-13_harness-debugging.md`
HD-1: "repair synthesis from the moved fact") is that the instrument must turn a
PROVEN flip into the repair it implies — or say, honestly, why the flip is not a
repair. `counterfactual.synthesize(plan, comparison)` is that call: pure, no
execution, derived only from what `plan` and `compare` already produced.

Contract:
  P1 fail -> ok IS a repair, naming the key from -> to
  P2 fail -> fail is NOT the cause and says so
  P3 ok -> ok has nothing to repair
  P4 ok -> fail is LOAD-BEARING (the changed fact introduced the failure)
  P5 a replay with no observation is refused, never guessed
  P6 the surfaces carry it: route response, tool line, CLI line, docs
  P7 the synthesis never mutates the plan and never raises on bad input

Deterministic: no server, no model, no network.
Run: python3 tests/acceptance/8dc2c098dcd0_repair_synthesis.py
"""
import json
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1344-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_CLI_STATE"] = os.path.join(TMP, "cli_session.json")
for d in ("data/sessions", "cfg"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.harness import counterfactual as CF  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


FAIL_CARD = {"id": "a1b2c3d4", "tool": "fs.read", "ok": False, "exit_code": 1,
             "args": json.dumps({"path": "missing.txt"}), "error": "No such file",
             "result": ""}
OK_CARD = {"id": "b2c3d4e5", "tool": "fs.read", "ok": True, "exit_code": 0,
           "args": json.dumps({"path": "README.md"}), "error": "", "result": "hello"}

plan = CF.plan(FAIL_CARD, {"path": "README.md"})
check("P0 the plan is the fail->ok intervention",
      plan.get("changed") == ["path"] and plan.get("original_args") == {"path": "missing.txt"},
      plan)

# ---- P1: fail -> ok is a repair ---------------------------------------------
cmp_fix = CF.compare(FAIL_CARD, {"ok": True, "exit_code": 0, "error": "", "result": "hello"})
rep = CF.synthesize(plan, cmp_fix)
check("P1a fail->ok is a repair", rep.get("repair") is True, rep)
check("P1b the flip is named", rep.get("flip") == "fail->ok", rep)
check("P1c the changed key carries from->to",
      rep.get("changes") == [{"key": "path", "from": "missing.txt", "to": "README.md"}],
      rep.get("changes"))
check("P1d the tool is named", rep.get("tool") == "fs.read", rep)
check("P1e the why names the fact",
      "path" in (rep.get("why") or "") and "README.md" in (rep.get("why") or ""),
      rep.get("why"))

# ---- P2: fail -> fail is not the cause ---------------------------------------
cmp_fail = CF.compare(FAIL_CARD, {"ok": False, "exit_code": 1,
                                  "error": "No such file", "result": ""})
rep2 = CF.synthesize(plan, cmp_fail)
check("P2a fail->fail is not a repair", rep2.get("repair") is False, rep2)
check("P2b the flip is named", rep2.get("flip") == "fail->fail", rep2)
check("P2c it says the fact is not the cause", "not the cause" in (rep2.get("why") or ""),
      rep2.get("why"))

# ---- P3: ok -> ok has nothing to repair --------------------------------------
plan_ok = CF.plan(OK_CARD, {"path": "other.py"})
check("P3-P0 the ok card's plan changed path",
      plan_ok.get("changed") == ["path"], plan_ok)
cmp_ok = CF.compare(OK_CARD, {"ok": True, "exit_code": 0, "error": "", "result": "hello"})
rep3 = CF.synthesize(plan_ok, cmp_ok)
check("P3a ok->ok is not a repair", rep3.get("repair") is False, rep3)
check("P3b the flip is named", rep3.get("flip") == "ok->ok", rep3)

# ---- P4: ok -> fail is load-bearing ------------------------------------------
cmp_break = CF.compare(OK_CARD, {"ok": False, "exit_code": 1, "error": "boom",
                                 "result": ""})
rep4 = CF.synthesize(plan_ok, cmp_break)
check("P4a ok->fail is not a repair", rep4.get("repair") is False, rep4)
check("P4b the flip is named", rep4.get("flip") == "ok->fail", rep4)
check("P4c it says the fact is load-bearing", "load-bearing" in (rep4.get("why") or ""),
      rep4.get("why"))

# ---- P5: no observation is refused -------------------------------------------
cmp_none = CF.compare(FAIL_CARD, None)
check("P5a the comparison itself is a verdict", cmp_none.get("verdict") == "no-result",
      cmp_none)
rep5 = CF.synthesize(plan, cmp_none)
check("P5b a missing observation is not a repair", rep5.get("repair") is False, rep5)
check("P5c the flip is named", rep5.get("flip") == "no-observation", rep5)

# ---- P6: the surfaces carry it -----------------------------------------------
API = open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"), encoding="utf-8").read()
FORGE = open(os.path.join(REPO, "src", "longrun", "core", "forge.py"), encoding="utf-8").read()
TOOLS = open(os.path.join(REPO, "src", "longrun", "tools", "tools.py"), encoding="utf-8").read()
DOC = open(os.path.join(REPO, "docs", "CLI.md"), encoding="utf-8").read()
check("P6a the route synthesizes the repair into its answer",
      "_cf.synthesize(plan" in API and '"repair"' in API, "api_v02")
check("P6b the tool reports the repair", "repair" in TOOLS, "tools.py")
check("P6c the CLI prints the repair", "repair" in FORGE, "forge.py")
check("P6d the docs name the repair", "repair" in DOC, "CLI.md")

# ---- P7: purity --------------------------------------------------------------
before_json = json.dumps(plan, sort_keys=True)
CF.synthesize(plan, cmp_fix)
check("P7a the synthesis does not mutate the plan",
      json.dumps(plan, sort_keys=True) == before_json)
bad = []
for args in ((None, None), ({}, {}), (plan, "not-a-dict"), (plan, {}),
             ({"original_args": "x", "args": "y", "changed": ["k"]}, cmp_fix)):
    try:
        r = CF.synthesize(*args)
        if not isinstance(r, dict) or "repair" not in r:
            bad.append((args, r))
    except Exception as exc:  # noqa: BLE001 — a synthesis must never raise
        bad.append((args, repr(exc)))
check("P7b bad input is a refusal, never a raise", not bad, bad)

print("\n---\nv1344: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
raise SystemExit(0 if all(RESULTS) else 1)
