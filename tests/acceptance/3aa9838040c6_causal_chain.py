#!/usr/bin/env python3
"""3aa9838040c6 — the counterfactual scores a CHAIN, not only one step (HD-1 residual).

HD-1's step instrument (`f325adfd01e8`, `8dc2c098dcd0`) answers WHETHER one fact moved the
observation and what repair it implies. The row's named residual
(`2026-11-13_harness-debugging.md` HD-1: "a multi-step causal score (CausalFlow
CRS) over a chain of step replays") is that the instrument must rank SEVERAL
recorded steps by responsibility — CausalFlow's `CRS(si) = I[V(τ′)=1]`, the
indicator that replacing step `si` alone flips the final outcome to success.
`counterfactual.score(steps)` is that pure aggregation: no execution, no model,
a derivation from the per-step `synthesize` output the chain runner produced.

Contract:
  S1 one responsible step -> `single-culprit`, and it is the ranking's head
  S2 several responsible steps -> `multiple-sufficient` (no unique cause)
  S3 none responsible -> `no-single-culprit` (needs a combination / all succeeded)
  S4 a refused step is scored 0, COUNTED, and its reason carried — never dropped
  S5 an empty chain and a non-list input are named, never crash
  S6 the surfaces carry it: route, chain body, tool action, CLI, registry, docs
  S7 the score never mutates its input and never raises on bad records

Deterministic: no server, no model, no network.
Run: python3 tests/acceptance/3aa9838040c6_causal_chain.py
"""
import json
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1345-")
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


REPAIR = {"repair": True, "flip": "fail->ok",
          "why": "the recorded call failed and the same call succeeds with "
                 "path=README.md — the failure depended on it"}
FF = {"repair": False, "flip": "fail->fail",
      "why": "the call fails with path=x too: the changed fact is not the cause"}
OO = {"repair": False, "flip": "ok->ok",
      "why": "the recorded call already succeeded: no failure to repair"}

check("S0 CHAIN_MAX bounds the chain", isinstance(CF.CHAIN_MAX, int) and CF.CHAIN_MAX > 0,
      CF.CHAIN_MAX)

# ---- S1: one responsible step is the culprit ---------------------------------
chain1 = [{"handle": "#a", "tool": "fs.read", "repair": REPAIR},
          {"handle": "#b", "tool": "fs.read", "repair": FF}]
sc1 = CF.score(chain1)
check("S1a one flips -> single-culprit", sc1.get("verdict") == "single-culprit", sc1)
check("S1b the culprit is the responsible step", sc1.get("culprit") == "#a", sc1)
check("S1c the ranking lists the responsible step", sc1.get("ranking") == ["#a"], sc1)
check("S1d the counts are exact",
      sc1.get("count") == {"total": 2, "responsible": 1, "refused": 0}, sc1.get("count"))
check("S1e the per-step rows carry crs + flip",
      sc1["steps"][0]["crs"] == 1 and sc1["steps"][0]["flip"] == "fail->ok"
      and sc1["steps"][1]["crs"] == 0, sc1.get("steps"))

# ---- S2: several responsible steps -> no unique cause ------------------------
chain2 = [{"handle": "#a", "repair": REPAIR},
          {"handle": "#b", "repair": dict(REPAIR, flip="fail->ok")}]
sc2 = CF.score(chain2)
check("S2a several flip -> multiple-sufficient",
      sc2.get("verdict") == "multiple-sufficient", sc2)
check("S2b there is no culprit", sc2.get("culprit") is None, sc2)
check("S2c the ranking keeps every responsible step",
      sc2.get("ranking") == ["#a", "#b"], sc2.get("ranking"))
check("S2d the note says there is no unique cause",
      "no unique cause" in (sc2.get("note") or ""), sc2.get("note"))

# ---- S3: none responsible ----------------------------------------------------
chain3 = [{"handle": "#a", "repair": OO}, {"handle": "#b", "repair": FF}]
sc3 = CF.score(chain3)
check("S3a none flips -> no-single-culprit",
      sc3.get("verdict") == "no-single-culprit", sc3)
check("S3b there is no culprit", sc3.get("culprit") is None, sc3)
check("S3c the ranking is empty", sc3.get("ranking") == [], sc3)

# ---- S4: a refused step is scored 0, counted, named --------------------------
chain4 = [{"handle": "#a", "repair": REPAIR},
          {"handle": "#c", "refused": True, "error": "tool 'fs.write' is not read-only"}]
sc4 = CF.score(chain4)
check("S4a the refusal does not hide the culprit",
      sc4.get("verdict") == "single-culprit" and sc4.get("culprit") == "#a", sc4)
check("S4b the refused step is counted",
      sc4.get("count", {}).get("refused") == 1, sc4.get("count"))
check("S4c the refused step is a row with crs 0 and its reason",
      sc4["steps"][1]["crs"] == 0 and sc4["steps"][1]["flip"] == "not-replayed"
      and "not read-only" in sc4["steps"][1]["why"], sc4["steps"][1])

# ---- S5: empty chain and non-list input --------------------------------------
sc5 = CF.score([])
check("S5a an empty chain is named", sc5.get("verdict") == "empty", sc5)
check("S5b its counts are zero",
      sc5.get("count") == {"total": 0, "responsible": 0, "refused": 0}, sc5.get("count"))
sc6 = CF.score("not-a-list")
check("S5c a non-list input is no-chain", sc6.get("verdict") == "no-chain", sc6)

# ---- S6: the surfaces carry it -----------------------------------------------
def read(rel):
    return open(os.path.join(REPO, *rel), encoding="utf-8").read()

API = read(("src", "longrun", "core", "api_v02.py"))
CFSRC = read(("src", "longrun", "harness", "counterfactual.py"))
TOOLS = read(("src", "longrun", "tools", "tools.py"))
FORGE = read(("src", "longrun", "core", "forge.py"))
REG = read(("src", "longrun", "tools", "registry.py"))
DOC = read(("docs", "CLI.md"))
ARCH = read(("docs", "ARCHITECTURE.md"))
check("S6a the chain body exists",
      "def counterfactual_chain_run(" in API, "api_v02")
check("S6b the route exists", "/counterfactual/chain" in API, "api_v02")
check("S6c the chain aggregates with score",
      "counterfactual_chain_run" in API and "_cf.score(" in API, "api_v02")
check("S6d the pure score + cap exist",
      "def score(" in CFSRC and "CHAIN_MAX" in CFSRC, "counterfactual.py")
check("S6e the tool action exists", "counterfactual_chain" in TOOLS, "tools.py")
check("S6f the CLI verb exists", "counterfactual-chain" in FORGE, "forge.py")
check("S6g the registry declares the action",
      "\"counterfactual_chain\"" in REG and "sessions.counterfactual_chain" in REG,
      "registry.py")
check("S6h the docs name the chain",
      "counterfactual/chain" in DOC and "CHAIN_MAX" in ARCH, "docs")

# ---- S7: purity --------------------------------------------------------------
before = json.dumps(chain1, sort_keys=True)
CF.score(chain1)
check("S7a the score does not mutate its input",
      json.dumps(chain1, sort_keys=True) == before)
bad = []
for inp in (None, 0, "x", [None, 1, "y"],
            [{"handle": "#a", "repair": "not-a-dict"}], [{}]):
    try:
        r = CF.score(inp)
        if not isinstance(r, dict) or "verdict" not in r:
            bad.append((inp, r))
    except Exception as exc:  # noqa: BLE001 — the score must never raise
        bad.append((inp, repr(exc)))
check("S7b bad input is a named verdict, never a raise", not bad, bad)

print("\n---\nv1345: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
raise SystemExit(0 if all(RESULTS) else 1)
