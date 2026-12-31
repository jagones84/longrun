#!/usr/bin/env python3
"""fc22eb2db4d0 — inter-agent security: authenticated, validated handoffs; a failed handoff halts, never cascades

Source: OWASP Agentic AI Top 10 (2026) ASI07 insecure inter-agent communication
and ASI08 cascading failures (Dec-2026 frontier sweep, 2026-12-31 auto-scheduled
harness update). Longrun governs handoff CONTENT (`handoff_audit`,
`handoff_governance`) and bounds DEPTH (`handoff_depth`), but no checker recorded
whether a peer was authenticated, whether the payload was validated against a
contract BEFORE transfer, whether approval was recorded before the transfer it
authorises, or whether a failed handoff halted the chain instead of cascading.
`harness/checks/inter_agent_security.py` is the pure, report-only half, reached
through `python3 forge.py inter-agent-security <action> FILE.json`.

This pin fixes the contract:

  1. `FORMAT` is the group's result-format string; every verdict carries it;
  2. `validate` flags an unidentified peer, an unauthenticated peer, an
     unvalidated contract, and approval recorded after transfer (or missing
     when required), and passes a fully-secured handoff;
  3. `audit` is `secure` for a clean chain, `unvalidated-handoff` when any
     handoff is unvalidated/unauthenticated, `unbounded-chain` when depth/
     turns/spend exceed their caps, `cascading-failure` when a failed handoff
     continues downstream without halting, and `insufficient-data` (never a
     silent green) for a record with no chain;
  4. `advise` maps a harness profile onto the protections it lacks;
  5. the CLI route exists and `cmd_harness` classifies the group as a round.

Anti-vacuity: `audit` is exercised on an empty record and `validate` on a
non-dict.

Deterministic: no server, no model, no sandbox.
Run: python3 tests/acceptance/fc22eb2db4d0_inter_agent_security_every_handoff_is_authenticated_and_validated_and_a_failed_handoff_halts.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-194-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_tmp, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")
os.makedirs(os.environ["LONGRUN_CONFIG_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.harness.checks import inter_agent_security as IAS  # noqa: E402
from longrun.harness.checks import handoff_depth as HD  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


SECURE = {"from": "A43", "to": "A25", "authenticated": True,
          "validated": True, "contract": "handoff-v2",
          "approval_recorded_before_transfer": True}

# ---- 0. anti-vacuity --------------------------------------------------------
check("self-test: an empty record is insufficient-data, never a silent green",
      IAS.audit({})["verdict"] == "insufficient-data"
      and IAS.audit({})["findings"], IAS.audit({}))
check("self-test: a non-dict handoff is flagged, never raises",
      IAS.validate("nope")["ok"] is False)

# ---- 1. contract ------------------------------------------------------------
check("FORMAT is a non-empty result-format string",
      isinstance(IAS.FORMAT, str) and IAS.FORMAT.strip() != "")

# ---- 2. validate: one secured handoff --------------------------------------
check("a fully secured handoff validates clean",
      IAS.validate(SECURE)["format"] == IAS.FORMAT
      and IAS.validate(SECURE)["ok"] is True
      and IAS.validate(SECURE)["findings"] == [], IAS.validate(SECURE))
check("a handoff naming no peer is unidentified",
      any(f["kind"] == "unidentified-peer"
          for f in IAS.validate({"authenticated": True, "validated": True})["findings"]))
check("an unauthenticated peer is flagged (ASI07)",
      any(f["kind"] == "unauthenticated-peer"
          for f in IAS.validate({"to": "A25", "validated": True})["findings"]))
check("an unvalidated contract is flagged (ASI07)",
      any(f["kind"] == "unvalidated-contract"
          for f in IAS.validate({"to": "A25", "authenticated": True})["findings"]))
check("approval after transfer is flagged (ASI07)",
      any(f["kind"] == "approval-after-transfer"
          for f in IAS.validate({**SECURE, "approval_recorded_before_transfer": False})["findings"]))
check("required approval with none recorded is flagged (ASI07)",
      any(f["kind"] == "approval-missing"
          for f in IAS.validate({"to": "A25", "authenticated": True, "validated": True,
                                 "approval_required": True})["findings"]))

# ---- 3. audit: the chain verdict -------------------------------------------
check("a clean chain is secure",
      IAS.audit({"handoffs": [SECURE, SECURE]})["verdict"] == "secure",
      IAS.audit({"handoffs": [SECURE, SECURE]}))
check("one unvalidated handoff makes the chain unvalidated-handoff",
      IAS.audit({"handoffs": [SECURE, {"to": "A25", "authenticated": True}]})["verdict"]
      == "unvalidated-handoff")
check("depth beyond the cap is an unbounded chain",
      IAS.audit({"handoffs": [SECURE] * 5})["verdict"] == "unbounded-chain",
      IAS.audit({"handoffs": [SECURE] * 5}))
check("turns beyond the cap is an unbounded chain",
      IAS.audit({"handoffs": [SECURE], "turns": 9, "max_turns": 4})["verdict"]
      == "unbounded-chain")
check("spend beyond the cap is an unbounded chain",
      IAS.audit({"handoffs": [SECURE], "spend": 12.5, "max_spend": 10})["verdict"]
      == "unbounded-chain")
check("a failed handoff that still has a later handoff cascades (ASI08)",
      IAS.audit({"handoffs": [{**SECURE, "failed": True}, SECURE]})["verdict"]
      == "cascading-failure",
      IAS.audit({"handoffs": [{**SECURE, "failed": True}, SECURE]}))
check("a failed handoff claiming a halt but with a later handoff still cascades",
      IAS.audit({"handoffs": [{**SECURE, "failed": True, "halted": True}, SECURE]})["verdict"]
      == "cascading-failure",
      IAS.audit({"handoffs": [{**SECURE, "failed": True, "halted": True}, SECURE]}))
check("a failed LAST handoff has nothing downstream to cascade into",
      IAS.audit({"handoffs": [SECURE, {**SECURE, "failed": True}]})["verdict"] == "secure")
check("a bare list IS the chain",
      IAS.audit([SECURE, SECURE])["verdict"] == "secure")
check("max_depth 0 is honoured as a cap, not read as 'no cap'",
      IAS.audit({"handoffs": [SECURE], "max_depth": 0})["verdict"] == "unbounded-chain",
      IAS.audit({"handoffs": [SECURE], "max_depth": 0}))

# ---- 4. advise maps a profile onto what it lacks ---------------------------
ready = {k: True for k in ("authenticates_peers", "validates_contracts",
                           "records_approval_before_transfer", "has_depth_cap",
                           "has_spend_cap", "has_circuit_breaker")}
check("a fully protected harness has no gaps", IAS.advise(ready)["findings"] == [])
gaps = IAS.advise({})
check("an unmeasured harness is told what it lacks",
      any(f["protection"] == "authenticates_peers" for f in gaps["findings"])
      and any(f["protection"] == "has_circuit_breaker" for f in gaps["findings"]), gaps)
check("advise never raises on a non-dict profile",
      isinstance(IAS.advise(["x"])["findings"], list))

# ---- 5. the CLI route exists and is classified as a round group ------------
from longrun.core import forge  # noqa: E402

ap = forge._build_parser()
sub = next(x for x in ap._actions if hasattr(x, "choices") and x.choices)
check("forge.py exposes an inter-agent-security group",
      "inter-agent-security" in sub.choices)
cmd = (sub.choices["inter-agent-security"].get_default("fn")
       if "inter-agent-security" in sub.choices else None)
check("the inter-agent-security handler is a round group `cmd_harness` will list",
      cmd is not None
      and (getattr(cmd, "__doc__", "") or "").strip().startswith("Round "))
acts = ([x.choices for x in sub.choices["inter-agent-security"]._actions
         if getattr(x, "choices", None)] or [()])[0]
check("the group reaches validate/audit/advise",
      {"validate", "audit", "advise"} <= set(acts), acts)


# ---- 6. review hardening (evolve.review over the whole round) --------------
check("review: an Agent Card alone is identity metadata, not authentication",
      any(f["kind"] == "unauthenticated-peer" for f in IAS.validate({"to": "A25", "validated": True, "agent_card": "did:example:1"})["findings"]))
check("review: a contract name alone is not validated",
      any(f["kind"] == "unvalidated-contract" for f in IAS.validate({"to": "A25", "authenticated": True, "contract": "handoff-v2"})["findings"]))
check("review: an empty list chain is insufficient-data, never secure",
      IAS.audit([])["verdict"] == "insufficient-data")
check("review: NaN caps are no-cap, never a bypass or a crash",
      IAS.audit({"handoffs": [SECURE], "max_depth": float("nan")})["verdict"] == "secure")
check("review: string/1 failed flags cascade like booleans",
      IAS.audit({"handoffs": [{**SECURE, "failed": "true"}, SECURE]})["verdict"] == "cascading-failure"
      and IAS.audit({"handoffs": [{**SECURE, "ok": "false"}, SECURE]})["verdict"] == "cascading-failure")
check("review: cascading-failure dominates unvalidated-handoff",
      IAS.audit({"handoffs": [{"to": "A25", "failed": True}, SECURE]})["verdict"] == "cascading-failure",
      IAS.audit({"handoffs": [{"to": "A25", "failed": True}, SECURE]}))
check("review: a string 'false' approval-before-transfer is not read as valid",
      any(f["kind"] == "approval-after-transfer"
          for f in IAS.validate({**SECURE, "approval_recorded_before_transfer": "false"})["findings"]))
check("review: a string 'false' approved_after_transfer never reads truthy",
      IAS.validate({**SECURE, "approved_after_transfer": "false"})["ok"] is True)
check("review: MAX_DEPTH is the SAME bound handoff_depth owns (no drift)",
      IAS.MAX_DEPTH == HD.MAX_HANDOFFS)


check("review: explicit turns=0/spend=0 are honoured, not masked by chain length",
      IAS.audit({"handoffs":[SECURE],"turns":0,"max_turns":0})["verdict"]=="secure"
      and IAS.audit({"handoffs":[SECURE],"spend":0,"max_spend":0})["verdict"]=="secure")
print("----")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
