#!/usr/bin/env python3
"""aed8dfba7702 — a routine fires in a detached session and hands its result off as a typed `handoff`.

WHY (orchestrator protocol W4, 2026-12-23): a due routine used to run its turn
INSIDE the agent's own session (`run_agent(agent_session, …)`) and a busy session
made `tick`/`run_now` SKIP and reschedule — so the routine either queued behind
the operator's turn or silently dropped a cycle. W4 detaches the fire: it runs on
its OWN per-routine session (`routine-<rid>`), so the agent session stays free,
and on completion the reply is delivered to the origin session as a typed
`handoff` event. The webhook `triage` inlet is EXEMPT by name (an in-session
advisory, plan_only).

Deterministic and offline: `_fire` is driven directly with the detached run and
the handoff delivery stubbed; the rest is read as source.

Run: python3 tests/acceptance/aed8dfba7702_a_routine_fires_in_a_detached_session_and_hands_its_result_off_as_a_typed_handoff.py
"""
import io
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="longrun-aed8-")
for _k in ("CONFIG_DIR", "DATA_DIR", "SESSIONS_DIR", "JOBS_FILE"):
    os.environ.setdefault("LONGRUN_" + _k, os.path.join(TMP, _k))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(rel):
    with io.open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


from longrun.orchestrate import routines  # noqa: E402
from longrun.util import inbox as _inbox  # noqa: E402

# ---- A: `_fire` runs detached and hands off ---------------------------------------
runs, deliveries = [], []
_orig_run_agent, _orig_deliver = routines.run_agent, _inbox.deliver
routines.run_agent = lambda sid, aim, **k: (runs.append((sid, aim)) or "the routine reply")
_inbox.deliver = lambda sid, text, **k: (deliveries.append((sid, text, k.get("kind"))) or
                                         {"ok": True, "mode": "handoff"})
try:
    routines.REGISTRY._fire({"id": "R9", "agent": "ghost-agent",
                             "aim": "check the night round"})
except Exception as e:  # noqa: BLE001
    check("A0 _fire did not raise", False, e)
finally:
    routines.run_agent, _inbox.deliver = _orig_run_agent, _orig_deliver

check("A1 the fire runs on its OWN detached session (routine-<rid>)",
      bool(runs) and runs[0][0] == "routine-R9", runs)
check("A2 the run carries the routine's aim", bool(runs) and "night round" in runs[0][1], runs)

# The origin session is the AGENT's session at fire time. `ghost-agent` resolves to
# no session offline, so the handoff step is conditional; prove it with a fake agent.
class _FakeReg:
    def resolve(self, aid):
        return {"id": aid, "session": "origin-sess"}


from longrun.agent import agents as agents_mod  # noqa: E402
_orig_resolve = agents_mod.REGISTRY.resolve
agents_mod.REGISTRY.resolve = _FakeReg().resolve
runs.clear()
deliveries.clear()
routines.run_agent = lambda sid, aim, **k: (runs.append((sid, aim)) or "the routine reply")
_inbox.deliver = lambda sid, text, **k: (deliveries.append((sid, text, k.get("kind"))) or
                                         {"ok": True, "mode": "handoff"})
try:
    routines.REGISTRY._fire({"id": "R9", "agent": "agent-x", "aim": "check the night round"})
finally:
    routines.run_agent, _inbox.deliver = _orig_run_agent, _orig_deliver
    agents_mod.REGISTRY.resolve = _orig_resolve

check("A3 the reply is handed off to the ORIGIN (agent) session, not the run session",
      bool(deliveries) and deliveries[0][0] == "origin-sess", deliveries)
check("A4 the handoff is a TYPED `handoff` event whose text names the routine",
      bool(deliveries) and deliveries[0][2] == "handoff"
      and "routine R9" in deliveries[0][1], deliveries)
check("A5 the handoff text carries the routine's reply",
      bool(deliveries) and "the routine reply" in deliveries[0][1], deliveries)

# ---- B: the source contract ------------------------------------------------------
ROUT = _read("src/longrun/orchestrate/routines.py")
TICK = ROUT.split("def tick(self", 1)[1].split("def _fire", 1)[0]
RUNNOW = ROUT.split("def run_now(self", 1)[1].split("REGISTRY =", 1)[0]
FIRE = ROUT.split("def _fire(self", 1)[1].split("def run_now", 1)[0]
check("B1 the due-tick no longer skips on a busy AGENT session",
      "self._busy(" not in TICK and "_reschedule" in TICK)
check("B2 run_now no longer skips on a busy AGENT session",
      "self._busy(" not in RUNNOW)
check("B3 _fire runs on a dedicated per-routine session and delivers a typed handoff",
      '"routine-%s" % rid' in FIRE and 'kind="handoff"' in FIRE
      and "run_agent(run_sid" in FIRE)
check("B4 the dead _busy helper is gone (no obsolete code)",
      "def _busy(" not in ROUT)
check("B5 the webhook triage is EXEMPT by name on run_agent",
      "core/webhooks.py" in ROUT and "EXEMPT" in ROUT)

import shutil  # noqa: E402
shutil.rmtree(TMP, ignore_errors=True)
print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
