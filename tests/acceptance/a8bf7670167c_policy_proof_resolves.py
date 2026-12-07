#!/usr/bin/env python3
"""a8bf7670167c (RED) — a guardrail `proof:` that names no test is not counted as proven.

Round 68 (`ea0f93cdcc63`) splits a never-fired guardrail into `never_fired_proof` (a test
proves it) and `never_fired_unproven` (the residue the operator must audit). But the
report TRUSTED the `proof:` string: a typo (`proof: v1378_control_api_host_alias`,
one letter short) still landed in `never_fired_proof`, so a genuinely unexercised,
unverified rule was reported as PROVEN — the one state the split exists to prevent.
Round 67/`903880d4ab55`/`a391e8df4e3f` made the report name its own defects (count drift, a broken
regex, a shadowed shipped rule); this closes the last one: a proof id is counted only
when it RESOLVES to a real acceptance test, and a dangling id is NAMED.

Contract:
  A  a rule whose proof resolves is in `never_fired_proof` (as before);
  B  a rule whose proof does NOT resolve is left in `never_fired_unproven`;
  C  the dangling id is named in `proof_unresolved`;
  D  the LIVE config's proofs all resolve (`proof_unresolved == []`);
  E  the AGENT sees the count in `self.info`.

Deterministic: config + registry (+ `self.info`); no server, no model, no network.
Run: python3 tests/acceptance/a8bf7670167c_policy_proof_resolves.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1420-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server                 # noqa: E402,F401 — breaks the import cycle
from longrun.tools import registry              # noqa: E402
from longrun.tools import tools as T            # noqa: E402

registry._external_tools = lambda: {}           # never start an MCP client in a test

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


SELF_ID = "a8bf7670167c_policy_proof_resolves"
DANGLING = "v1420_this_test_does_not_exist"

# --- A: a proof that resolves is counted ------------------------------------
PROVEN = {"tools": {"shell.exec": {"enabled": True, "approval": "auto",
                                   "deny": [{"pattern": "PROVEN-NEVER-FIRES",
                                             "proof": SELF_ID}]}},
          "approvals": {"mode": "normal"}}
registry.load_config = lambda reload=False: PROVEN
rep = registry.policy_report()
check("A1 a rule with a RESOLVING proof is in never_fired_proof",
      rep["never_fired_proof"] == {"shell.exec:deny:PROVEN-NEVER-FIRES": SELF_ID},
      rep["never_fired_proof"])
check("A2 it is not in the unproven residue",
      rep["never_fired_unproven"] == [], rep["never_fired_unproven"])
check("A3 nothing is dangling",
      rep.get("proof_unresolved") == [], rep.get("proof_unresolved"))

# --- B/C: a proof that does NOT resolve is not counted ----------------------
DANGLE = {"tools": {"shell.exec": {"enabled": True, "approval": "auto",
                                   "deny": [{"pattern": "DANGLING-NEVER-FIRES",
                                             "proof": DANGLING}]}},
          "approvals": {"mode": "normal"}}
registry.load_config = lambda reload=False: DANGLE
rep2 = registry.policy_report()
check("B1 the dangling rule is never-fired",
      rep2["never_fired"] == ["shell.exec:deny:DANGLING-NEVER-FIRES"], rep2["never_fired"])
check("B2 it is NOT counted as proven",
      rep2["never_fired_proof"] == {}, rep2["never_fired_proof"])
check("B3 it lands in the unproven residue",
      rep2["never_fired_unproven"] == ["shell.exec:deny:DANGLING-NEVER-FIRES"],
      rep2["never_fired_unproven"])
check("C1 the dangling id is NAMED",
      rep2.get("proof_unresolved") == ["shell.exec:deny:DANGLING-NEVER-FIRES -> " + DANGLING],
      rep2.get("proof_unresolved"))

# --- D: the LIVE config's proofs all resolve --------------------------------
import importlib                                      # noqa: E402
importlib.reload(registry)
registry._external_tools = lambda: {}
live = registry.policy_report()
check("D1 every proof in the shipped config resolves",
      live.get("proof_unresolved") == [], live.get("proof_unresolved"))
check("D2 the shipped config still has proven never-fired rules",
      isinstance(live.get("never_fired_proof"), dict), live.get("never_fired_proof"))

# --- E: the AGENT sees the count --------------------------------------------
info = T.execute("self", {"action": "info"})
pol = info.get("policy") or {}
check("E1 self.info carries the dangling-proof count",
      "proof_unresolved" in pol, pol)
check("E2 its note names a resolving test",
      "resolve" in str(pol.get("note") or "").lower(), pol.get("note"))

print("\n---\nv1420: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
