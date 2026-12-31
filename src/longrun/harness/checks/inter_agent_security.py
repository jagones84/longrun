#!/usr/bin/env python3
"""Inter-agent security — every handoff carries a validated, authenticated contract.

Source: OWASP Agentic AI Top 10 (2026) ASI07 insecure inter-agent communication
and ASI08 cascading failures, mapped to MCP/A2A attack patterns (Dec-2026
frontier sweep, 2026-12-31 round). Longrun already governs handoff CONTENT
(`handoff_audit`, `handoff_governance`) and bounds DEPTH (`handoff_depth`),
but neither records whether a peer was authenticated, whether the payload was
validated against a contract BEFORE transfer, whether approval was recorded
before the transfer it authorises, or whether a failed handoff halted the
chain instead of cascading downstream. This module is that missing
measurement — a caller-supplied record of handoffs in, a deterministic
verdict out.

  * `validate(handoff)` — one handoff: authenticated peer, validated contract,
                          approval recorded before transfer.
  * `audit(record)`     — the whole chain: unvalidated handoffs, unbounded
                          depth/turn/spend, failures that cascaded.
  * `advise(profile)`   — map a harness profile onto the ASI07/ASI08 gaps it has.

Pure: dicts/lists in, findings out; inputs never mutated; never raises.
"""
from __future__ import annotations

FORMAT = "longrun-inter-agent-security/1"

VERDICTS = ("secure", "unvalidated-handoff", "unbounded-chain",
            "cascading-failure", "insufficient-data")

#: Frontier depth bound (Microsoft, via `handoff_depth`): more than four
#: agent-to-agent handoffs almost always fails.
MAX_DEPTH = 4


def _num(value):
    try:
        return float(value)
    except Exception:  # noqa: BLE001 — a missing/non-numeric cap is "no cap"
        return None


def _truthy(value):
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "authenticated",
                                          "validated", "approved", "ok")
    return bool(value)


def _peer(handoff):
    return (str(handoff.get("to") or handoff.get("receiver") or "").strip()
            or str(handoff.get("from") or handoff.get("sender") or "").strip())


def handoffs(record):
    """The handoff list of a record (a bare list IS the chain)."""
    if isinstance(record, list):
        return [h for h in record if isinstance(h, dict)]
    rec = record if isinstance(record, dict) else {}
    for key in ("handoffs", "chain", "transfers", "edges"):
        rows = rec.get(key)
        if isinstance(rows, list):
            return [h for h in rows if isinstance(h, dict)]
    return []


def validate(handoff):
    """One handoff: authenticated peer, contract validated, approval first."""
    h = handoff if isinstance(handoff, dict) else {}
    findings = []
    if not _peer(h):
        findings.append({"kind": "unidentified-peer",
                         "detail": "handoff names no sender/receiver (no Agent Card identity)"})
    authenticated = _truthy(h.get("authenticated")) or _truthy(h.get("auth")) \
        or bool(str(h.get("agent_card") or h.get("card") or "").strip())
    if not authenticated:
        findings.append({"kind": "unauthenticated-peer",
                         "detail": "peer not authenticated (ASI07)"})
    validated = _truthy(h.get("validated")) or _truthy(h.get("contract_validated")) \
        or bool(str(h.get("contract") or h.get("schema") or "").strip())
    if not validated:
        findings.append({"kind": "unvalidated-contract",
                         "detail": "payload transferred without a validated contract (ASI07)"})
    # Approval that lands after the transfer it authorises is no approval.
    if h.get("approval_recorded_before_transfer") is False or h.get("approved_after_transfer"):
        findings.append({"kind": "approval-after-transfer",
                         "detail": "approval recorded after transfer, not before it (ASI07)"})
    elif "approval_required" in h and _truthy(h.get("approval_required")) \
            and not _truthy(h.get("approval_recorded_before_transfer")) \
            and not _truthy(h.get("approved")):
        findings.append({"kind": "approval-missing",
                         "detail": "approval required but none recorded before transfer (ASI07)"})
    return {"format": FORMAT, "peer": _peer(h), "findings": findings,
            "ok": not findings}


def _caps(record):
    rec = record if isinstance(record, dict) else {}
    md = _num(rec.get("max_depth"))
    return {
        "max_depth": md if md is not None else MAX_DEPTH,
        "max_turns": _num(rec.get("max_turns")),
        "max_spend": _num(rec.get("max_spend")),
    }


def audit(record):
    """The ASI07/ASI08 verdict over a whole handoff chain."""
    rec = record if isinstance(record, dict) else {}
    rows = handoffs(record)
    findings = []
    if not rows and not isinstance(record, list):
        findings.append({"kind": "no-handoffs",
                         "detail": "record carries no handoff chain to audit"})
        return {"format": FORMAT, "verdict": "insufficient-data",
                "handoffs": 0, "findings": findings}
    caps = _caps(record)
    for i, h in enumerate(rows):
        for f in validate(h)["findings"]:
            findings.append({**f, "index": i, "peer": _peer(h)})
        # ASI08: a failed handoff that did not halt cascades downstream.
        failed = h.get("failed") is True or h.get("ok") is False
        halted = _truthy(h.get("halted")) or _truthy(h.get("breaker_tripped")) \
            or _truthy(h.get("aborted"))
        if failed and not halted and i < len(rows) - 1:
            findings.append({"kind": "cascading-failure", "index": i,
                             "peer": _peer(h),
                             "detail": "failed handoff continued downstream without halting (ASI08)"})
    depth = _num(rec.get("depth"))
    chain_depth = depth if depth is not None else float(len(rows))
    if chain_depth > caps["max_depth"]:
        findings.append({"kind": "depth-exceeded",
                         "detail": "chain depth %g exceeds cap %g" % (chain_depth, caps["max_depth"])})
    turns = _num(rec.get("turns")) or float(len(rows))
    if caps["max_turns"] is not None and turns > caps["max_turns"]:
        findings.append({"kind": "turns-exceeded",
                         "detail": "turns %g exceeds cap %g" % (turns, caps["max_turns"])})
    spend = _num(rec.get("spend")) or _num(rec.get("cost"))
    if caps["max_spend"] is not None and spend is not None and spend > caps["max_spend"]:
        findings.append({"kind": "spend-exceeded",
                         "detail": "spend %g exceeds cap %g" % (spend, caps["max_spend"])})
    if rows and caps["max_turns"] is None and caps["max_spend"] is None \
            and _num(rec.get("depth")) is None and len(rows) > caps["max_depth"]:
        findings.append({"kind": "no-chain-caps",
                         "detail": "chain longer than the depth bound with no turn/spend cap recorded"})
    kinds = {f["kind"] for f in findings}
    if kinds & {"unvalidated-contract", "unauthenticated-peer", "unidentified-peer",
                "approval-after-transfer", "approval-missing"}:
        verdict = "unvalidated-handoff"
    elif kinds & {"depth-exceeded", "turns-exceeded", "spend-exceeded", "no-chain-caps"}:
        verdict = "unbounded-chain"
    elif "cascading-failure" in kinds:
        verdict = "cascading-failure"
    elif findings:
        verdict = "unvalidated-handoff"
    else:
        verdict = "secure"
    return {"format": FORMAT, "verdict": verdict, "handoffs": len(rows),
            "caps": caps, "findings": findings}


def advise(profile):
    """Map a harness profile onto the ASI07/ASI08 protections it lacks."""
    p = profile if isinstance(profile, dict) else {}
    gaps = []
    checks = (
        ("authenticates_peers", "peer authentication / Agent Card identity (ASI07)"),
        ("validates_contracts", "contract validation before transfer (ASI07)"),
        ("records_approval_before_transfer", "approval recorded before transfer (ASI07)"),
        ("has_depth_cap", "a depth cap on handoff chains (ASI07/ASI08)"),
        ("has_spend_cap", "a spend/turn cap on handoff chains (ASI08)"),
        ("has_circuit_breaker", "a breaker that halts a failed chain (ASI08)"),
    )
    for key, label in checks:
        if not _truthy(p.get(key)):
            gaps.append({"kind": "missing-protection", "protection": key,
                         "detail": "no %s" % label})
    return {"format": FORMAT,
            "verdict": "secure" if not gaps else "unvalidated-handoff",
            "findings": gaps, "gaps": gaps}
