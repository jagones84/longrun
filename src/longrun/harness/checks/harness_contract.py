#!/usr/bin/env python3
"""Harness contract — checkable evidence for a harness property, not a green unit test.

Source: Kharkov, Erata, Omidvar-Tehrani, Mukherjee, *KiroLean: Lean-Checked
Contracts for Context, Memory, and Tool Use in Agent Harnesses* (arXiv:2612.33911,
2026-12-21, AWS AI Labs / NVIDIA). An agentic harness is modelled as interacting
extended state machines — context assembly, persistent memory, tool coordination,
concurrent tasks — coupled through events and shared state; their correctness
contracts (ownership, tool permissions, persistence, cancellation, sound
read-only approval) depend on event orderings and argument combinations that
LOCAL UNIT TESTS miss. KiroLean's discipline this module measures:

  * a proof establishes a SCOPED guarantee under its stated ASSUMPTIONS — a
    property "proved" with no assumptions is not a guarantee over the harness;
  * a FAILED PROOF ATTEMPT is NOT a refutation — a contract is refuted only
    when a COUNTEREXAMPLE is REPRODUCED against the unmodified implementation;
  * a contract with no attempt at all is UNTESTED, and broader end-to-end
    coverage stays incomplete even when scoped proofs pass.

Longrun ships executable checks (`harness/harness_coverage.py`, the ETCSLV
self-rating, `plan/verify.py`) but no artifact that records, per harness
property, whether a claim is PROVED-with-assumptions or REFUTED-with-a-reproduced
counterexample — so a green battery can hide a contract that was never checked.

Pure and report-only: a caller-supplied set of contracts in, a verdict out. Each
contract carries `status` (`proved` | `refuted` | `unproved` | `untested`),
`assumptions` (the proof's stated assumptions, a list), `reproduced` (a
counterexample reproduced against the unmodified implementation) and `kind`.

  * `classify(contract)` — the contract's evidence class, per the discipline above.
  * `audit(record)`      — counts, the false refutations and the unscoped proofs.
  * `coverage(record)`   — the fraction of properties with checkable evidence.
  * `advise(profile)`    — map a harness profile onto the contract discipline it lacks.

Nothing here proves anything: a `proved` row is taken as stated by the caller.
"""
from __future__ import annotations

FORMAT = "longrun-harness-contract/1"

# What checkable evidence a contract can carry.
CLASSES = ("proved", "refuted", "unproved", "untested",
           "unscoped-proof", "unconfirmed-refutation")

STATUSES = ("proved", "refuted", "unproved", "untested")


def _contracts(record):
    return [c for c in (record or {}).get("contracts") or [] if isinstance(c, dict)]


def classify(contract):
    """The evidence class of one harness contract.

    A `proved` status whose proof states no assumption is `unscoped-proof`: it
    guarantees nothing about the harness. A `refuted` status whose counterexample
    was NOT reproduced is `unconfirmed-refutation`: a failed proof attempt alone
    is not a refutation. Only a reproduced counterexample is `refuted`.
    """
    c = contract or {}
    status = str(c.get("status") or "untested").strip().lower()
    assumptions = c.get("assumptions")
    if not isinstance(assumptions, (list, tuple)):
        assumptions = [a for a in (assumptions, ) if a]
    has_assumptions = any(str(a).strip() for a in assumptions)
    reproduced = bool(c.get("reproduced"))
    if status == "proved":
        return "proved" if has_assumptions else "unscoped-proof"
    if status == "refuted":
        return "refuted" if reproduced else "unconfirmed-refutation"
    if status == "unproved":
        return "unproved"
    return "untested"


def audit(record):
    """Counts, the false refutations and the unscoped proofs.

    `insufficient-data` when no contract is supplied. `gaps` when any contract
    is unproved, untested, an unscoped proof or an unconfirmed refutation — the
    record never reads as fully verified while a property could still be wrong.
    """
    contracts = _contracts(record)
    classes = [classify(c) for c in contracts]
    counts = {k: classes.count(k) for k in CLASSES}
    findings = []
    for c, k in zip(contracts, classes):
        if k == "unconfirmed-refutation":
            findings.append({"kind": "unconfirmed-refutation",
                             "contract": str(c.get("id") or ""),
                             "why": "a failed proof attempt is not a refutation: reproduce a counterexample"})
        elif k == "unscoped-proof":
            findings.append({"kind": "unscoped-proof",
                             "contract": str(c.get("id") or ""),
                             "why": "a proof with no stated assumptions is not a guarantee over the harness"})
    if not contracts:
        verdict = "insufficient-data"
        findings.append({"kind": "no-contracts",
                         "why": "a contract audit needs at least one property to classify"})
    elif counts["proved"] == len(contracts):
        verdict = "contracts-verified"
    else:
        verdict = "gaps"
    return {"format": FORMAT, "verdict": verdict, "contracts": len(contracts),
            **{k.replace("-", "_"): counts[k] for k in CLASSES},
            "findings": findings}


def coverage(record):
    """The fraction of properties that carry checkable evidence.

    A property has checkable evidence when it is `proved` (with assumptions) or
    `refuted` (with a reproduced counterexample); unproved, untested, unscoped
    proofs and unconfirmed refutations carry none.
    """
    contracts = _contracts(record)
    classes = [classify(c) for c in contracts]
    evidenced = sum(1 for k in classes if k in ("proved", "refuted"))
    total = len(contracts)
    if not total:
        return {"format": FORMAT, "contracts": 0, "evidenced": 0,
                "coverage": None, "verdict": "insufficient-data",
                "findings": [{"kind": "no-contracts",
                              "why": "coverage is a fraction over at least one contract"}]}
    ratio = evidenced / total
    verdict = "covered" if evidenced == total else "partial"
    return {"format": FORMAT, "contracts": total, "evidenced": evidenced,
            "coverage": round(ratio, 4), "verdict": verdict, "findings": []}


def advise(profile):
    """Map a harness profile onto the contract discipline it lacks."""
    have = {str(k) for k, v in (profile or {}).items() if v}
    findings = []
    checks = (
        ("catalogs_contracts", "no-catalog",
         "name the harness properties (ownership, permissions, persistence, cancellation) as contracts"),
        ("states_assumptions", "no-assumptions",
         "a proof without stated assumptions is not a guarantee over the harness"),
        ("reproduces_counterexamples", "no-reproduction",
         "a failed proof attempt is not a refutation: reproduce the counterexample first"),
        ("connects_to_callers", "no-caller-check",
         "connect a model result to the implementation through the real callers and runtime"),
        ("marks_untested", "no-untested-mark",
         "a property with no attempt is untested, never silently green"),
    )
    for key, kind, why in checks:
        if key not in have:
            findings.append({"kind": kind, "why": why})
    return {"format": FORMAT, "findings": findings}
