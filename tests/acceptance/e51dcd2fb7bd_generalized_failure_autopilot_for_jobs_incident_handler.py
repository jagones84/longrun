#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (generalized failure autopilot for jobs incident handler) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""e51dcd2fb7bd — generalized failure autopilot for jobs incident handler

WHY: the per-concept audit ("Failure autopilot", agents-memory) found the
pieces scoped, not general: `core/self_repair.py` bounds attempts/cooldown/
escalation ONLY for rolled-back self-evolution, `model/rllm.py` knows error
dispositions (transient/quota/budget), `harness/effect_recovery.py` knows
idempotent effect recovery, `memory/checkpoints.py` has idempotency keys —
but no shared incident-state object or safe-to-retry gate for general jobs.

The contract pinned here:
  * ONE reusable handler (`core/incident_handler.py`) classifies a failure
    (rllm vocabulary: transient/quota/budget + permanent), collects evidence
    into an incident state object (id, unit id, classification, attempts,
    retry budget, state transitions);
  * the safe-to-retry gate retries ONLY transient + idempotent units —
    quota/budget/permanent and non-idempotent units are NEVER auto-retried;
  * a retry is followed by a caller-supplied verify; unverified recovery
    keeps consuming the bounded budget, then ESCALATES at the cap;
  * with no retry callback the handler only proposes/records (conservative);
  * `core/self_repair.py` is a CONSUMER of the handler: its policy is the
    handler's gate specialised, and its existing behaviour is unchanged.

Deterministic: no model, no network, no server (retry/verify are injected).
Run: python3 tests/acceptance/e51dcd2fb7bd_generalized_failure_autopilot_for_jobs_incident_handler.py
"""
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="autopilot-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DB"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DATA_DIR"):
    os.makedirs(os.environ["LONGRUN_" + _k], exist_ok=True)
os.environ["LONGRUN_WD_STATE"] = os.path.join(TMP, "evo")
os.makedirs(os.environ["LONGRUN_WD_STATE"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import incident_handler as ih   # noqa: E402
from longrun.core import self_repair as sr        # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


# --- A: classification reuses the rllm disposition vocabulary ----------------
check("A1 timeout is transient", ih.classify_failure(TimeoutError("timed out")) == "transient")
check("A2 HTTP 503 is transient", ih.classify_failure("HTTP Error 503: Service Unavailable") == "transient")
check("A3 HTTP 429 is quota", ih.classify_failure("HTTP Error 429: Too Many Requests") == "quota")
check("A4 HTTP 402 is budget", ih.classify_failure("HTTP Error 402: Payment Required") == "budget")
check("A5 HTTP 401 is permanent", ih.classify_failure("HTTP Error 401: Unauthorized") == "permanent")
check("A6 an unclassifiable error is permanent (never auto-retried)",
      ih.classify_failure(ValueError("bogus widget state")) == "permanent")

# --- B: defaults equal self_repair's current values --------------------------
h = ih.IncidentHandler()
check("B1 default retry budget equals self_repair MAX_ATTEMPTS",
      h.max_attempts == sr.MAX_ATTEMPTS, (h.max_attempts, sr.MAX_ATTEMPTS))
check("B2 default cooldown equals self_repair COOLDOWN_S",
      h.cooldown_s == sr.COOLDOWN_S, (h.cooldown_s, sr.COOLDOWN_S))

# --- C: transient + idempotent is retried and verified -----------------------
calls = {"retry": 0, "verify": 0}


def ok_retry():
    calls["retry"] += 1
    return True


def ok_verify():
    calls["verify"] += 1
    return True


out = h.handle("job-1", TimeoutError("timed out"), idempotent=True,
               retry=ok_retry, verify=ok_verify, now=1000.0)
inc = out["incident"]
check("C1 transient+idempotent is retried once and verified",
      out["action"] == "recovered" and calls == {"retry": 1, "verify": 1}, (out, calls))
check("C2 the incident object carries id/unit/classification/attempts/budget",
      bool(inc["id"]) and inc["unit_id"] == "job-1"
      and inc["classification"] == "transient" and inc["attempts"] == 1
      and inc["retry_budget"] == sr.MAX_ATTEMPTS, inc)
check("C3 the incident records its state transitions",
      [t["state"] for t in inc["history"]][0] == "recorded"
      and inc["state"] == "verified"
      and any(t["state"] == "retrying" for t in inc["history"]), inc["history"])
check("C4 evidence is collected (error + disposition)",
      "timed out" in str(inc["evidence"].get("error"))
      and inc["evidence"].get("disposition") == "transient", inc["evidence"])
check("C5 the incident is recorded on the handler (shared incident state)",
      getattr(h.incidents.get(inc["id"]), "unit_id", None) == "job-1", list(h.incidents))

# --- D: never auto-retried: permanent / quota / budget / non-idempotent ------
for label, err, idem in (
        ("permanent", "HTTP Error 401: Unauthorized", True),
        ("quota", "HTTP Error 429: Too Many Requests", True),
        ("budget", "HTTP Error 402: Payment Required", True),
        ("non-idempotent transient", TimeoutError("timed out"), False)):
    calls2 = {"retry": 0}
    hh = ih.IncidentHandler()
    out2 = hh.handle("job-x", err, idempotent=idem,
                     retry=lambda: calls2.__setitem__("retry", calls2["retry"] + 1),
                     verify=lambda: True, now=1000.0)
    check("D %s is NEVER retried and is escalated/recorded" % label,
          calls2["retry"] == 0 and out2["action"] == "escalated"
          and out2["incident"]["state"] == "escalated", (out2, calls2))

# --- E: idempotency signals from effect_recovery / checkpoints ---------------
eff_ok = {"obligations": [{"id": "o1", "action": "send"}],
          "evidence": [{"obligation": "o1", "kind": "rejected"}],
          "capabilities": {"send": {"idempotent": True}},
          "proposed": [{"obligation": "o1", "action": "retry"}]}
eff_bad = {"obligations": [{"id": "o1", "action": "send"}],
           "evidence": [{"obligation": "o1", "kind": "timeout"}],
           "capabilities": {"send": {"idempotent": False}},
           "proposed": [{"obligation": "o1", "action": "retry"}]}
check("E1 effect_recovery retry-safe evidence allows the gate",
      ih.effect_recovery_allows_retry(eff_ok) is True)
check("E2 effect_recovery duplicate-risk evidence blocks the gate",
      ih.effect_recovery_allows_retry(eff_bad) is False)
check("E3 a checkpoint idempotency key marks a unit idempotent",
      ih.unit_is_idempotent({"id": "u", "idempotency_key": "turn:s:1"}) is True
      and ih.unit_is_idempotent({"id": "u", "idempotent": True}) is True
      and ih.unit_is_idempotent({"id": "u"}) is False)
calls3 = {"retry": 0}
out3 = ih.IncidentHandler().handle(
    "job-eff", TimeoutError("timed out"), effect_record=eff_bad,
    retry=lambda: calls3.__setitem__("retry", calls3["retry"] + 1),
    verify=lambda: True, now=1000.0)
check("E4 handle() honours the effect_recovery signal (no retry)",
      calls3["retry"] == 0 and out3["action"] == "escalated", out3)

# --- F: verify failure consumes the budget, then escalates at the cap --------
calls4 = {"retry": 0}
out4 = ih.IncidentHandler().handle(
    "job-2", TimeoutError("timed out"), idempotent=True,
    retry=lambda: calls4.__setitem__("retry", calls4["retry"] + 1) or True,
    verify=lambda: False, now=1000.0)
check("F1 an unverified retry is not a recovery: budget spent, then escalation",
      calls4["retry"] == sr.MAX_ATTEMPTS and out4["action"] == "escalated"
      and out4["incident"]["attempts"] == sr.MAX_ATTEMPTS
      and out4["incident"]["state"] == "escalated", (out4, calls4))

pre = ih.IncidentHandler().new_incident("job-3", TimeoutError("timed out"),
                                        idempotent=True, now=1000.0)
pre.attempts = pre.retry_budget
calls5 = {"retry": 0}
out5 = ih.IncidentHandler().handle(
    "job-3", TimeoutError("timed out"), idempotent=True, incident=pre,
    retry=lambda: calls5.__setitem__("retry", calls5["retry"] + 1),
    verify=lambda: True, now=1000.0)
check("F2 a pre-exhausted budget escalates at the cap without retrying",
      calls5["retry"] == 0 and out5["action"] == "escalated", out5)

old = ih.IncidentHandler().new_incident("job-4", TimeoutError("timed out"),
                                        idempotent=True, now=1000.0)
old.attempts = old.retry_budget
old.last_ts = 1000.0
calls6 = {"retry": 0}
out6 = ih.IncidentHandler().handle(
    "job-4", TimeoutError("timed out"), idempotent=True, incident=old,
    retry=lambda: calls6.__setitem__("retry", calls6["retry"] + 1) or True,
    verify=lambda: True, now=1000.0 + sr.COOLDOWN_S + 10)
check("F3 after the cooldown the counter resets (a new problem, not a loop)",
      calls6["retry"] == 1 and out6["action"] == "recovered", (out6, calls6))

def boom():
    raise RuntimeError("still down")

out7 = ih.IncidentHandler().handle("job-5", TimeoutError("timed out"),
                                   idempotent=True, retry=boom,
                                   verify=lambda: True, now=1000.0)
check("F4 a retry that raises is an attempt, not a crash; cap escalates",
      out7["action"] == "escalated"
      and out7["incident"]["attempts"] == sr.MAX_ATTEMPTS, out7)

# --- G: no retry callback => propose/record only (conservative default) ------
out8 = ih.IncidentHandler().handle("job-6", TimeoutError("timed out"),
                                   idempotent=True, now=1000.0)
check("G1 without a retry callback nothing is executed, only recorded",
      out8["action"] == "recorded" and out8["incident"]["attempts"] == 0
      and out8["incident"]["state"] == "recorded", out8)

# --- H: self_repair is a consumer, behaviour preserved -----------------------
src_sr = open(os.path.join(REPO, "src", "longrun", "core", "self_repair.py"),
              encoding="utf-8").read()
check("H1 self_repair delegates to the generalized handler",
      "incident_handler" in src_sr, "no incident_handler reference in self_repair.py")
REC = {"tag": "evo/watchdog-failed-20261203-999999", "error": "SyntaxError"}
check("H2 policy: no record => none", sr.policy(None).get("action") == "none")
p = sr.policy(REC, {}, now=1000)
check("H3 policy: first failure => repair attempt 1",
      p.get("action") == "repair" and p.get("attempts") == 1, p)
p = sr.policy(REC, {"attempts": 2, "last_ts": 999}, now=1000)
check("H4 policy: at the cap => escalate", p.get("action") == "escalate", p)
p = sr.policy(REC, {"attempts": 2, "last_ts": 0}, now=sr.COOLDOWN_S + 10)
check("H5 policy: after the cooldown => repair attempt 1 again",
      p.get("action") == "repair" and p.get("attempts") == 1, p)

print("\n---")
print("e51dcd2fb7bd: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
