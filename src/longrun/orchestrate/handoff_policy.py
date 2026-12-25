#!/usr/bin/env python3
"""Handoff topology policy — directed edges + budgets + typed I/O. Pure.

Source: Dec-2026 orchestration surveys (docs/RESEARCH-frontier-harnesses-2026-12-15.md §1):
- Microsoft Agent Framework BUILD 2026 handoff orchestration: declare the agents
  and the directed edges; the framework injects the handoff tools. Topology and
  guardrails stay with the developer; routing stays with the agents.
- Dec-2026 multi-agent shifts: hard execution budgets (cap maximum handoff hops),
  typed input/output schemas validated before the orchestrator advances state,
  scoped context passing (forward only verified fields, never the whole
  transcript), parent-child OpenTelemetry spans across workers.

Longrun mapping: `orchestrate/jobs.py` already persists handoff injects +
delivery receipts (`record_handoff` / `handoff_state`), but accepts ANY
sender -> recipient pair, counts NO hops, validates NO payload shape, and
forwards caller-chosen free text. This module is the deterministic policy half:

- `allowed(edge, topology)`: directed-edge check over a declared topology.
- `budget_ok(trail, max_hops)`: hard hop budget over the handoff trail.
- `validate_payload(payload, schema)`: typed I/O check (required fields +
  primitive types) before the orchestrator advances.
- `scoped_forward(payload, fields)`: scoped context passing — project only
  the verified fields the next worker needs.
- `admit(sender, recipient, payload, trail, policy)`: ONE verdict composing the
  four, each check running ONLY when its policy is declared. This is the entry
  the live handoff path calls, so the four decisions are enforced instead of
  merely available.

Pure: dicts/lists in, verdict dicts out; never raises, never touches the store.
`orchestrate/jobs.py` owns persistence AND the config reader
(`handoff_policy_config`); this module owns the decision.
"""

from __future__ import annotations

FORMAT = "longrun-handoff-policy/1"


def allowed(sender=None, recipient=None, topology=None):
    """Check a directed handoff edge against a declared topology. Pure.

    `topology`: {sender: [allowed recipients]} or {"*": [...]} for an open
    lane. A composite sender "type:id" (e.g. "job:J17") matches a lane keyed
    by the composite, by its type prefix, by its id suffix, or by "*".
    Empty/None topology means "undeclared — deny" (fail-closed, the
    Microsoft direction: topology stays with the developer).
    Returns {"ok": bool, "reason": str}.
    """
    try:
        frm = str(sender or "").strip()
        to = str(recipient or "").strip()
        if not frm or not to:
            return {"format": FORMAT, "ok": False, "reason": "sender+recipient required"}
        topo = dict(topology or {})
        if not topo:
            return {"format": FORMAT, "ok": False, "reason": "no topology declared"}
        keys = [frm]
        if ":" in frm:
            # Type lane + namespaced id lane ("id:J9") — a bare id suffix
            # must not collide with another namespace's type lane.
            keys += [frm.split(":", 1)[0], "id:" + frm.rsplit(":", 1)[-1]]
        lanes, matched = [], False
        for k in keys:
            if k in topo:
                matched = True
                _lane = topo.get(k) or []
                if isinstance(_lane, str):
                    _lane = [_lane]
                try:
                    lanes += list(_lane)
                except Exception:  # noqa: BLE001 — a non-iterable lane means no lane
                    pass
        if not matched and "*" in topo:
            # "*" is a fallback lane only: an explicit lane, when present,
            # restricts the sender and is never widened by the wildcard.
            matched = True
            _lane = topo.get("*") or []
            if isinstance(_lane, str):
                _lane = [_lane]
            try:
                lanes += list(_lane)
            except Exception:  # noqa: BLE001 — a non-iterable lane means no lane
                pass
        if not matched:
            return {"format": FORMAT, "ok": False,
                    "reason": "sender %r not in topology" % frm}
        ok = to in lanes
        if ok:
            return {"format": FORMAT, "ok": True, "reason": "edge declared"}
        return {"format": FORMAT, "ok": False,
                "reason": "edge %s->%s not declared" % (frm, to)}
    except Exception:
        return {"format": FORMAT, "ok": False, "reason": "malformed input"}


def _fallback_hops():
    """The configured fallback hop cap (`limits.handoff_max_hops`, 0 = no cap).

    Read live through context_limits; a broken config means no cap, never a
    literal. The live handoff path declares its own cap in
    `jobs.handoff.max_hops` — this only serves callers that pass none.
    """
    try:
        from longrun.model import context_limits as _cl
        return _cl.limit("handoff_max_hops")
    except Exception:  # noqa: BLE001 — a broken config means no cap
        return 0


def budget_ok(trail=None, max_hops=None):
    """Enforce a hard handoff-hop budget over the trail. Pure.

    `trail`: ordered list of handoff receipts/edges so far. Denies when
    len(trail) >= max_hops — the supervisor/verifier bounce guard (Dec-2026:
    uncapped retries silently drain budgets and stall queues).
    `max_hops=None` reads the configured fallback (`limits.handoff_max_hops`).
    `max_hops <= 0` means "no cap" (Longrun 0-means-no-cap convention).
    """
    try:
        cap = int(max_hops) if max_hops is not None else _fallback_hops()
    except (TypeError, ValueError):
        cap = _fallback_hops()
    try:
        depth = len(list(trail or []))
    except Exception:
        depth = 0
    if cap <= 0:
        return {"format": FORMAT, "ok": True, "reason": "no cap", "depth": depth}
    if depth < cap:
        return {"format": FORMAT, "ok": True, "reason": "within budget", "depth": depth}
    return {"format": FORMAT, "ok": False,
            "reason": "hop budget exhausted (%d/%d)" % (depth, cap),
            "depth": depth}


_SIMPLE_TYPES = {
    "string": str, "integer": int, "number": (int, float),
    "boolean": bool, "array": list, "object": dict,
}


def validate_payload(payload=None, schema=None):
    """Validate a typed handoff payload before advancing state. Pure.

    `schema`: {"required": [...], "properties": {name: {"type": ...}}}.
    Checks presence of required fields + primitive type names only — no
    nested validators, no model calls. Returns {"ok", "missing", "mistyped"}.
    """
    try:
        data = dict(payload or {})
    except Exception:
        return {"format": FORMAT, "ok": False, "missing": ["payload"],
                "mistyped": [], "reason": "payload must be an object"}
    try:
        sch = dict(schema or {})
    except Exception:
        sch = {}
    required = sch.get("required") or []
    props = sch.get("properties") or {}
    try:
        required = list(required)
    except Exception:
        required = []
    try:
        props = dict(props)
    except Exception:
        props = {}
    missing = [str(k) for k in required if k not in data]
    mistyped = []
    for name, spec in props.items():
        if name not in data:
            continue
        try:
            want = str((spec or {}).get("type") or "").strip().lower()
        except Exception:
            continue
        if not want or want not in _SIMPLE_TYPES:
            continue
        expect = _SIMPLE_TYPES[want]
        val = data.get(name)
        # bool is a subclass of int: an integer field must not accept a bool.
        if want == "integer" and isinstance(val, bool):
            mistyped.append(str(name))
        elif not isinstance(val, expect):
            mistyped.append(str(name))
    ok = not missing and not mistyped
    out = {"format": FORMAT, "ok": ok, "missing": missing, "mistyped": mistyped}
    out["reason"] = "valid" if ok else "invalid payload"
    return out


def scoped_forward(payload=None, fields=None):
    """Project only the verified fields the next worker needs. Pure.

    Scoped context passing (Dec-2026): never forward the whole transcript —
    the orchestrator passes exactly the named fields, so downstream context
    cannot be polluted by unreviewed keys. Unknown fields are dropped, never
    an error.
    """
    try:
        data = dict(payload or {})
    except Exception:
        data = {}
    try:
        keep = [str(f) for f in (fields or [])]
    except Exception:
        keep = []
    out = {k: data[k] for k in keep if k in data}
    return {"format": FORMAT, "fields": out, "dropped": len(data) - len(out)}


def admit(sender=None, recipient=None, payload=None, trail=None, policy=None):
    """ONE admission verdict for a live handoff, composing the four checks. Pure.

    A check runs ONLY when its policy is DECLARED; an undeclared field is
    skipped, so an empty/None ``policy`` admits unchanged. That keeps the
    shipped default behaviour until the operator declares a rule — wiring the
    policy must never alter today's deliveries.

    ``policy``: {"topology": {sender:[recipients]}, "max_hops": int,
    "schema": {"required":[...], "properties":{...}}, "fields": [names]}.
    Returns ``{"format", "ok", "reason", "checks", "payload"}`` where ``payload``
    is the (possibly scoped) dict the caller forwards. Never raises: an internal
    error ADMITS, because a guard bug must not drop a handoff.
    """
    safe = dict(payload) if isinstance(payload, dict) else {}
    try:
        pol = dict(policy or {})
    except Exception:
        pol = {}
    out = {"format": FORMAT, "ok": True, "reason": "", "checks": {}, "payload": safe}
    try:
        topo = pol.get("topology") or {}
        if topo:
            r = allowed(sender, recipient, topo)
            out["checks"]["edge"] = r
            if not r.get("ok"):
                out["ok"] = False
                out["reason"] = r.get("reason") or "edge denied"
        cap = pol.get("max_hops") or 0
        if cap:
            r = budget_ok(trail, cap)
            out["checks"]["budget"] = r
            if not r.get("ok"):
                out["ok"] = False
                out["reason"] = r.get("reason") or "hop budget exhausted"
        schema = pol.get("schema") or {}
        if schema:
            r = validate_payload(payload, schema)
            out["checks"]["payload"] = r
            if not r.get("ok"):
                out["ok"] = False
                out["reason"] = r.get("reason") or "invalid payload"
        fields = pol.get("fields") or []
        if fields:
            r = scoped_forward(payload, fields)
            out["checks"]["scoped"] = {"ok": True, "dropped": r.get("dropped")}
            out["payload"] = r.get("fields") or {}
    except Exception:  # noqa: BLE001 — a guard bug admits, never drops a handoff
        return {"format": FORMAT, "ok": True, "reason": "policy error — admitted",
                "checks": {}, "payload": safe}
    return out
