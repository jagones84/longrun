#!/usr/bin/env python3
"""HITL review package + resumable run envelope. Pure.

Source: Dec-2026 HITL consensus (2026-12-16 round):
- Gate BY CONSEQUENCE (irreversible/costly/regulated/high-blast-radius), gate
  IN THE WORKFLOW not the prompt, three layers per gate (trigger -> review
  package -> resume policy with policy_version + external_state_version +
  required_role), safe timeout + backup reviewer, MEASURE the gate.
- Promptessor/Agents SDK pattern: interruptible run, resumable `RunState`
  (serialize/restore), `RequestPort` + checkpoints, revalidation, expiration,
  fail-closed timeouts. Decisions: Approve / Modify / Deny(=Reject) /
  Escalate / Request-info. Review package: action+reason+evidence+effect+
  reversibility+policy.
- Pickaxe 2026: In-loop (gated) / On-loop (monitor+pause) / Out-of-loop
  (auto); always-gate 5 (deploy, external comms, money >~$100, delete data,
  permission changes); approval fatigue: humans miss 1 in 3 malicious commands
  at volume — graduated autonomy at <5% error, high-risk stays gated.
- OWASP 2026 ASI09: missing final verification before execution is a top risk.

Longrun mapping: `tools/approvals.py` already owns the durable queue +
timeout/expired + fatigue stats + audit chain, and `core/api_v02.py` owns the
live `RunState` — but there is NO portable review package (a reviewer cannot
see effect+reversibility+policy in one bundle) and NO serializable checkpoint
envelope for interrupt/resume across restarts. This module is the pure half:
build the package, validate the decision, pack/unpack the checkpoint. The
queue and the loop own persistence/enforcement. Pure: dicts in, verdicts out;
never raises.

Status (2026-12-16): pending-integration — no live caller yet; tools/approvals.py (the durable queue)
owns the live path. Wiring is a separate evolve; this module is the
tested pure half, landed deliberately ahead of it.
"""

from __future__ import annotations

import json
import time

FORMAT = "longrun-approval-review/1"

DECISIONS = ("approve", "modify", "reject", "escalate", "request-info")
ALWAYS_GATE = ("deploy", "external-comms", "money", "delete-data", "permissions")


def build_package(action=None, reason=None, evidence=None, effect=None,
                  reversibility=None, policy_version=None,
                  external_state_version=None, required_role=None,
                  consequence=None):
    """Build the portable review package a reviewer decides on. Pure.

    Required: action. Recommended: reason, evidence, effect, reversibility,
    policy_version, external_state_version, required_role, consequence.
    Returns {"ok", "package" | "missing"} — fail-closed on missing action.
    """
    try:
        act = str(action or "").strip()
    except Exception:
        act = ""
    if not act:
        return {"format": FORMAT, "ok": False, "missing": ["action"],
                "reason": "action required (fail-closed)"}
    pkg = {
        "format": FORMAT,
        "action": act[:512],
        "reason": str(reason or "")[:2000],
        "evidence": _bounded(evidence, 4000),
        "effect": _bounded(effect, 2000),
        "reversibility": str(reversibility or "unknown")[:256],
        "policy_version": str(policy_version or "unknown")[:128],
        "external_state_version": str(external_state_version or "unknown")[:128],
        "required_role": str(required_role or "operator")[:128],
        "consequence": str(consequence or "unclassified")[:128],
        "ts": time.time(),
    }
    return {"format": FORMAT, "ok": True, "package": pkg}


def _bounded(value, cap):
    """Cap a package field: strings truncate; dict/list pass through only
    while their JSON form fits the cap, else a truncated JSON string —
    an unbounded evidence bundle must not ride into serialization."""
    if isinstance(value, str):
        return value[:cap]
    if isinstance(value, (dict, list)):
        try:
            dump = json.dumps(value, default=str)
        except Exception:
            dump = str(value)
        if len(dump) <= cap:
            return value
        return dump[:cap] + "…[truncated]"
    return str(value or "")[:cap]


def validate_decision(decision=None, package=None, by=None, role=None):
    """Validate a reviewer decision against the package. Pure, fail-closed."""
    try:
        d = str(decision or "").strip().lower().replace("deny", "reject")
    except Exception:
        d = ""
    if d not in DECISIONS:
        return {"format": FORMAT, "ok": False,
                "reason": "decision must be one of %s" % ("/".join(DECISIONS,))}
    pkg = package if isinstance(package, dict) else {}
    if not pkg.get("action"):
        return {"format": FORMAT, "ok": False,
                "reason": "no review package (fail-closed)"}
    want_role = str(pkg.get("required_role") or "").strip().lower()
    if role is not None and want_role and str(role).strip().lower() != want_role:
        return {"format": FORMAT, "ok": False,
                "reason": "decision by role %r, package requires %r (fail-closed)"
                          % (str(role)[:128], want_role)}
    out = {"format": FORMAT, "ok": True, "decision": d,
           "by": str(by or "human")[:128], "ts": time.time(),
           "policy_version": str(pkg.get("policy_version") or "unknown")[:128]}
    if d == "modify":
        out["note"] = "resume with modified action; revalidate before dispatch"
    elif d == "escalate":
        out["note"] = "route to backup reviewer; original approval does not resume"
    elif d == "request-info":
        out["note"] = "run stays paused; resume needs a new evidence bundle"
    return out


def checkpoint(run_id=None, package=None, state=None):
    """Pack a serializable interrupt checkpoint (RunState envelope). Pure."""
    try:
        rid = str(run_id or "").strip()
    except Exception:
        rid = ""
    if not rid:
        return {"format": FORMAT, "ok": False, "reason": "run_id required"}
    return {"format": FORMAT, "ok": True, "envelope": {
        "format": FORMAT, "run_id": rid,
        "package": package if isinstance(package, dict) else {},
        "state": state if isinstance(state, dict) else {},
        "ts": time.time(), "resumable": True}}


def restore(envelope=None, expected_state_version=None):
    """Revalidate a checkpoint before resume. Fail-closed on version drift or
    missing run_id. Pure."""
    env = envelope if isinstance(envelope, dict) else {}
    rid = str(env.get("run_id") or "").strip()
    if not rid:
        return {"format": FORMAT, "ok": False,
                "reason": "checkpoint has no run_id (fail-closed)"}
    pkg = env.get("package") if isinstance(env.get("package"), dict) else {}
    if expected_state_version is not None:
        want = str(expected_state_version)
        got = str(pkg.get("external_state_version") or "")
        if not got or got == "unknown" or got != want:
            # Missing/unknown version is drift, not a pass: fail closed.
            return {"format": FORMAT, "ok": False,
                    "reason": "external state moved %r -> %r; revalidate" % (got, want)}
    return {"format": FORMAT, "ok": True, "run_id": rid,
            "package": pkg, "state": env.get("state") if isinstance(env.get("state"), dict) else {}}


def needs_gate(consequence=None):
    """True when the consequence class is in the always-gate 5. Pure."""
    try:
        c = str(consequence or "").strip().lower().replace(" ", "-").replace("_", "-")
    except Exception:
        return True  # unclassifiable consequence: gate it (fail-closed)
    return c in ALWAYS_GATE
