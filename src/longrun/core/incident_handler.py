#!/usr/bin/env python3
"""Generalized failure autopilot for jobs — ONE reusable incident handler.

The per-concept audit ("Failure autopilot", agents-memory) found the pieces
scoped, not general: `core/self_repair.py` bounded attempts/cooldown/escalation
ONLY for rolled-back self-evolution, `model/rllm.py` knew error dispositions,
`harness/effect_recovery.py` knew idempotent effect recovery and
`memory/checkpoints.py` carried idempotency keys — but there was no shared
incident-state object or safe-to-retry gate for general job failures.

This module is that generalization, extracted as its own module next to
`self_repair` rather than folded INTO it: `self_repair` is 379 lines of
watchdog-specific machinery (brief, launch, mechanical settle, boot hook),
while this handler is the pure policy every job caller needs. `self_repair`
is a CONSUMER of it — its `policy()` is this handler's gate specialised to
the repair turn (transient + idempotent by construction) — not a second
parallel implementation.

Pipeline: classify the failure (the `rllm.classify_retry` vocabulary —
transient / quota / budget — plus `permanent` for rllm's fatal/unknown) →
collect evidence into an `Incident` (id, unit id, classification, attempts,
retry budget, state transitions) → safe-to-retry gate → verify after retry
(caller-supplied callback) → escalate to a human at the cap (recorded).

Safety, conservative by construction:
  * retry ONLY when the classification is transient AND the unit is
    idempotent; quota / budget / permanent are NEVER auto-retried;
  * idempotency comes from the caller, from an effect_recovery adjudication
    (`effect_recovery_allows_retry`), or from a checkpoint idempotency key
    on the unit (`unit_is_idempotent`) — absent a signal, NOT idempotent;
  * with no retry callback the handler only proposes/records;
  * no destructive actions anywhere in this module;
  * budgets/cooldowns are config-driven in the existing env style
    (`LONGRUN_REPAIR_MAX` / `LONGRUN_REPAIR_COOLDOWN`, the same knobs
    `self_repair` already reads), defaults equal to self_repair's values.

Library-level: job callers opt in via `IncidentHandler.handle(...)`; this
module does not rewire them.
"""
import os
import time
import uuid
from dataclasses import dataclass, field

#: Dispositions that may ever be retried (only together with idempotency).
CLASSIFICATIONS = ("transient", "quota", "budget", "permanent")
#: Incident states, in the order a recovered incident walks them.
STATES = ("recorded", "retrying", "verified", "escalated")


def _env_int(name, default):
    try:
        return int(os.environ.get(name, "") or default)
    except (TypeError, ValueError):
        return default


#: Retry budget / cooldown: the SAME env knobs self_repair reads, so the
#: defaults are self_repair's current values by construction (2 / 3600s).
DEFAULT_MAX_ATTEMPTS = _env_int("LONGRUN_REPAIR_MAX", 2)
DEFAULT_COOLDOWN_S = _env_int("LONGRUN_REPAIR_COOLDOWN", 3600)


def classify_failure(err):
    """Classify one failure in the rllm disposition vocabulary + permanent.

    Reuses `model.rllm.classify_retry` (the ONE classifier); its `fatal`
    (config/auth/contract) and `unknown` (fail fast) both map to
    `permanent` here: neither may ever be auto-retried by a job autopilot.
    """
    try:
        from longrun.model.rllm import classify_retry
        disposition = classify_retry(err).get("disposition")
    except Exception:  # noqa: BLE001 — classification must never raise
        disposition = None
    if disposition in ("transient", "quota", "budget"):
        return disposition
    return "permanent"


def unit_is_idempotent(unit):
    """Idempotency signal on a job unit: explicit flag or a checkpoint key.

    `memory/checkpoints.create(..., idempotency_key=K)` makes re-issuing
    safe by construction, so a unit carrying such a key counts as
    idempotent. No signal ⇒ False (conservative).
    """
    if not isinstance(unit, dict):
        return False
    return bool(unit.get("idempotent") or unit.get("idempotency_key"))


def effect_recovery_allows_retry(record):
    """Idempotency signal from `harness/effect_recovery.adjudicate`.

    True only when the adjudication proves the proposed retry safe: the
    obligation's next step is `retry-safe` and no `retry-would-duplicate`
    finding exists. Anything else (including a malformed record) ⇒ False.
    """
    try:
        from longrun.harness.effect_recovery import adjudicate
        out = adjudicate(record)
    except Exception:  # noqa: BLE001
        return False
    if any(f.get("kind") == "retry-would-duplicate"
           for f in out.get("findings") or []):
        return False
    rows = out.get("obligations") or []
    return bool(rows) and all(r.get("next") == "retry-safe" for r in rows)


@dataclass
class Incident:
    """Shared incident state for one failed unit (the audit's missing object)."""

    unit_id: str
    classification: str = "permanent"
    idempotent: bool = False
    attempts: int = 0
    retry_budget: int = DEFAULT_MAX_ATTEMPTS
    error: str = ""
    evidence: dict = field(default_factory=dict)
    state: str = "recorded"
    history: list = field(default_factory=list)
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    created_ts: float = 0.0
    last_ts: float | None = None

    def transition(self, state, why="", now=None):
        self.state = state
        self.history.append({"state": state, "why": str(why)[:300],
                             "ts": time.time() if now is None else float(now),
                             "attempts": self.attempts})
        return self

    def to_dict(self):
        return {"id": self.id, "unit_id": self.unit_id,
                "classification": self.classification,
                "disposition": self.classification,
                "idempotent": bool(self.idempotent),
                "attempts": self.attempts, "retry_budget": self.retry_budget,
                "state": self.state, "history": list(self.history),
                "evidence": dict(self.evidence),
                "created_ts": self.created_ts, "last_ts": self.last_ts}


class IncidentHandler:
    """Classify → gate → (retry + verify) → escalate, bounded and recorded."""

    def __init__(self, max_attempts=None, cooldown_s=None):
        self.max_attempts = (DEFAULT_MAX_ATTEMPTS if max_attempts is None
                             else int(max_attempts))
        self.cooldown_s = (DEFAULT_COOLDOWN_S if cooldown_s is None
                           else float(cooldown_s))
        self.incidents = {}

    # -- incident lifecycle --------------------------------------------------
    def new_incident(self, unit_id, error=None, classification=None,
                     idempotent=False, evidence=None, now=None):
        now = time.time() if now is None else float(now)
        cls = classification or classify_failure(error)
        if cls not in CLASSIFICATIONS:
            cls = "permanent"
        ev = dict(evidence or {})
        ev.setdefault("error", str(error)[:1000] if error is not None else "")
        ev.setdefault("disposition", cls)
        inc = Incident(unit_id=str(unit_id), classification=cls,
                       idempotent=bool(idempotent),
                       retry_budget=self.max_attempts,
                       error=ev["error"], evidence=ev, created_ts=now,
                       last_ts=now)
        inc.transition("recorded", "failure classified %s" % cls, now=now)
        self.incidents[inc.id] = inc
        return inc

    # -- the safe-to-retry gate (pure decision over one incident) ------------
    def gate(self, incident, now=None):
        """`{"action": "retry"|"escalate", "attempts": n, "why": ...}`.

        Retry ONLY for transient + idempotent, under the budget. A last
        attempt older than the cooldown resets the counter: a fresh failure
        later is a new problem, not a repetition of the same loop.
        """
        now = time.time() if now is None else float(now)
        attempts = int(incident.attempts or 0)
        if incident.last_ts is None or (now - float(incident.last_ts)) > self.cooldown_s:
            attempts = 0
        if incident.classification != "transient":
            return {"action": "escalate", "attempts": attempts,
                    "why": ("%s failures are never auto-retried — a human "
                            "must decide" % incident.classification)}
        if not incident.idempotent:
            return {"action": "escalate", "attempts": attempts,
                    "why": ("unit is not idempotent — re-issuing it could "
                            "duplicate its effect; a human must decide")}
        if attempts >= int(incident.retry_budget or self.max_attempts):
            return {"action": "escalate", "attempts": attempts,
                    "why": ("retry budget exhausted after %d attempt(s) — "
                            "a human must decide" % attempts)}
        return {"action": "retry", "attempts": attempts + 1,
                "why": "transient failure on an idempotent unit"}

    # -- the autopilot ---------------------------------------------------------
    def handle(self, unit_id, error=None, *, classification=None,
               idempotent=None, unit=None, effect_record=None, retry=None,
               verify=None, incident=None, now=None):
        """Run one failure through the autopilot; returns a result dict.

        `retry`/`verify` are caller-supplied callbacks. Without `retry` the
        handler only proposes/records. A retry counts as a recovery only
        when `verify` (when given) returns truthy; otherwise the bounded
        loop spends the next attempt, and the cap escalates — recorded on
        the incident either way. Never raises on a failing callback.

        When an existing `incident` is passed, the gate runs on THAT
        incident's recorded classification/idempotency — the fresh
        `classification`/`idempotent` arguments do NOT override them
        (gate semantics unchanged). The fresh `error` is not dropped,
        though: it is appended to the incident's evidence as an
        `additional_errors` entry, so a later reader can see the new
        failure that re-entered the handler.
        """
        now = time.time() if now is None else float(now)
        if idempotent is None:
            # Every signal present must agree the unit is safe to re-issue;
            # with no signal at all the unit is NOT idempotent.
            signals = []
            if unit is not None:
                signals.append(unit_is_idempotent(unit))
            if effect_record is not None:
                signals.append(effect_recovery_allows_retry(effect_record))
            idempotent = bool(signals) and all(signals)
        inc = incident or self.new_incident(
            unit_id, error, classification=classification,
            idempotent=bool(idempotent), now=now)
        if incident is not None:
            self.incidents[inc.id] = inc
            if error is not None:
                # Record the fresh failure as evidence (see docstring);
                # the incident's own classification/idempotency still
                # govern the gate — nothing here re-decides them.
                inc.evidence.setdefault("additional_errors", []).append(
                    {"error": str(error)[:1000], "ts": now})
            if not inc.history:
                inc.transition("recorded", "failure classified %s"
                               % inc.classification, now=now)
        if retry is None:
            return {"action": "recorded", "incident": inc.to_dict(),
                    "why": "no retry callback — proposal recorded only"}
        while True:
            decision = self.gate(inc, now=now)
            if decision["action"] != "retry":
                inc.attempts = decision["attempts"]
                inc.transition("escalated", decision["why"], now=now)
                self._publish(inc, "escalated")
                return {"action": "escalated", "incident": inc.to_dict(),
                        "why": decision["why"]}
            inc.attempts = decision["attempts"]
            inc.last_ts = now
            inc.transition("retrying", decision["why"], now=now)
            ok, detail = False, ""
            try:
                retry()
                ok = True
            except Exception as e:  # noqa: BLE001 — a failed retry is data
                detail = str(e)[:300]
            if ok and verify is not None:
                try:
                    ok = bool(verify())
                except Exception as e:  # noqa: BLE001
                    ok, detail = False, str(e)[:300]
                if not ok and not detail:
                    detail = "verify did not confirm the recovery"
            if ok:
                inc.transition("verified", "retry verified", now=now)
                self._publish(inc, "recovered")
                return {"action": "recovered", "incident": inc.to_dict(),
                        "why": "retry verified"}
            inc.evidence.setdefault("attempt_errors", []).append(
                {"attempt": inc.attempts, "error": detail})
            # loop: the gate re-decides (budget / cap) on the next pass

    @staticmethod
    def _publish(incident, action):
        try:
            from longrun.core.events import publish
            publish("job.incident", action=action, incident=incident.id,
                    unit=incident.unit_id,
                    classification=incident.classification,
                    attempts=incident.attempts)
        except Exception:  # noqa: BLE001 — recording must never crash a job
            pass
