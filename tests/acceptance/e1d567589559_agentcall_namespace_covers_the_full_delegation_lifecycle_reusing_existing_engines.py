#!/usr/bin/env python3
"""e1d567589559 — agentcall OWNS every verb, shares one delivery library.

2026-12-12 (evo/agentcall-step2): step 1 owned launch/read/job-wait; step 2
moves steer/stop/message-wait off `sessions.*` forwards onto the shared
delivery library (`util.delivery`: send / wait_on / abort — the SAME engine
the message-box and `sessions.*` use). Nothing here calls another tool:
no dispatcher import at all (`graph` stays the only integrator). Delegation
addressing (A-id via the delegate resolver) plus the delegation scope
(coordinator subtree; architect/telegram pass automatically).

Locked here (stubbed engine — deterministic, no server):
  * 5 schemas, all origin delegation; verb routing both spellings;
  * launch owned (keys, clearing, delivery line); steer/stop/wait(message)
    owned through the shared delivery library with resolver + scope;
  * zero tool-to-tool calls: the dispatcher is never even imported;
  * steer resolves agent->session, refuses unknown/outside-subtree;
  * card: 5 label branches + args branches + the shared sheet renderer.
Run: python3 tests/acceptance/e1d567589559_....py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


def src(rel):
    with open(os.path.join(REPO, rel)) as f:
        return f.read()


A = src("src/longrun/tools/promoted/agentcall.py")
C = src("webui/assets/app/04-toolcards.js")

# --- A: static ------------------------------------------------------------------
verbs = ["launch", "steer", "read", "wait", "stop"]
check("A1 five schemas, all gated by org position (delegation)",
      all('"agentcall.%s"' % v in A for v in verbs)
      and A.count('"_origin": "delegation"') == 5
      and '"_origin": "exclusive"' not in A)
check("A2 verb routing both spellings",
      all('"%s"' % v in A for v in verbs) and "agentcall." in A)
check("A3 owned engines: gated entry + shared delivery library",
      "architect.execute" in A
      and '"job.create"' in A and '"job.dispatch"' in A and '"job.wait"' in A
      and '"delegate.status"' in A
      and ("util.delivery" in A or "util import delivery" in A)
      and "delivery.send" in A and "delivery.wait_on" in A
      and "delivery.abort" in A
      # 2026-12-12: the resolver is reached through its PUBLIC seam, never the
      # private function (encapsulation ratchet) — same ONE rule, no copy.
      and "resolve_agent_session" in A and "coordinator_scope" in A
      and "_resolve_agent_session" not in A)
check("A4 every verb owned: keys, clearing, delivery line, never a tool call",
      "_AGENTCALL_KEYS" in A and "agentcall_keys" in A
      and "def _clear_coordinator(" in A and "inbox" in A and "report(" in A
      and "def _resolve_delegate(" in A
      and "from longrun.tools import" not in A
      and "import longrun.tools" not in A)
check("A5 card: 5 labels + args branches + shared sheet",
      all('t === "agentcall.%s"' % v in C for v in verbs)
      and "_jobSheetInto(card, _aj)" in C)

# --- B: discovery ---------------------------------------------------------------
sys.path.insert(0, os.path.join(REPO, "src"))
try:
    from longrun.core import matrix as _mtx
    pmap = _mtx.discover_promoted_tools()
    found = sorted(str(k) for k in pmap if str(k).startswith("agentcall."))
    check("B1 promoted discovery exposes all five verbs",
          found == ["agentcall.launch", "agentcall.read", "agentcall.steer",
                    "agentcall.stop", "agentcall.wait"], str(found))
except Exception as e:  # noqa: BLE001
    check("B1 promoted discovery exposes all five verbs", False, repr(e)[:120])

# --- C: EXECUTED with a stubbed gated entry --------------------------------------
import longrun.tools.promoted.agentcall as AC

gated = []
tools_calls = []


def _fake_arch_execute(name, args, run_id=None):
    gated.append((name, dict(args)))
    if name == "job.create":
        return {"ok": True, "job": {"id": "J7", "agents": ["A1"]}}
    if name == "job.dispatch":
        return {"ok": True, "job": "J7", "status": "running"}
    if name == "job.wait":
        return {"ok": True, "job": "J7", "status": "done", "state": "done"}
    if name == "delegate.status":
        return {"ok": True, "agent": "A1", "running": True}
    return {"ok": False, "error": "unexpected " + name}


sent = []
waited = []
aborted = []


def _fake_send(session, text, from_session=None, idempotency_key="", via=None, **unit):
    sent.append((session, text, from_session, idempotency_key))
    return {"ok": True, "session": session, "mode": "steer",
            "message_id": "M1", "queue_depth": 1,
            "stdout": "delivered into the peer's RUNNING turn (queue depth 1)."}


# STALE-PIN REPOINT (2026-12-30): `delivery.wait_on` now takes
# (message_id, timeout_secs, caller_session) — the steer-aware wait. The stub
# still spelled the old two-arg form, so the verb raised TypeError.
def _fake_wait_on(message_id, timeout_secs=180, caller_session=None):
    waited.append((message_id, timeout_secs))
    return {"ok": True, "state": "done", "message_id": message_id,
            "session": "sess-A1", "reply": "pong",
            "stdout": "peer completed; response follows:\npong"}


def _fake_abort(session):
    aborted.append(session)
    return {"ok": True, "session": session, "aborted_runs": ["run-1"],
            "stdout": "stop[sess-A1]: abort flag set; 1 live run aborted"}


import longrun.agent.architect as _ARCH
import longrun.util.delivery as _DELIVERY
_ARCH.execute = _fake_arch_execute
_DELIVERY.send = _fake_send
_DELIVERY.wait_on = _fake_wait_on
_DELIVERY.abort = _fake_abort
_ARCH._resolve_agent_session = lambda ref: (None, None) if ref == "ghost" else ("sess-A1", {"id": "A1"})
_ARCH.coordinator_scope = lambda run_id: {"A9"} if run_id == "outsider" else None
AC._clear_coordinator = lambda jid: {"ok": True}
# STALE-PIN REPOINT (2026-12-30, register 2026-12-30-1925): J67.1 put the
# reuse-hygiene gate AHEAD of job.create, so an unrelated injected session is
# refused before the gated engine is ever reached (C1 came back
# reuse_hygiene_reset_required, gated empty). The gate has its own pin — stub
# it here so this pin keeps locking the launch SEQUENCE it was written for.
from longrun.agent import reuse_hygiene as _RH
_RH.check_reuse = lambda sid, aim, reuse=None: {"ok": True}
AC._AGENTCALL_KEYS.clear()

r = AC._launch({"agents": ["A1", "A2"], "aim": "do", "deps": {"A2": ["A1"]},
                "blocked_by": ["J1"]}, run_id="S1")
check("C1 launch owns the engine through the gated entry",
      r.get("ok") and r.get("job") == "J7" and r.get("workers") == ["A1", "A2"]
      and r.get("mode") == "dispatched", str(r.get("mode")))
names = [c[0] for c in gated]
check("C2 launch sequence: create then dispatch, no tool wrap",
      names == ["job.create", "job.dispatch"] and not tools_calls,
      str(names))
create_args = gated[0][1]
check("C3 create carries workers+aim+deps+blocked_by through the gate",
      create_args.get("agents") == ["A1", "A2"]
      and create_args.get("aim") == "do"
      and create_args.get("deps") == {"A2": ["A1"]}
      and create_args.get("blocked_by") == ["J1"], str(create_args))
out = r.get("stdout") or ""
check("C4 stdout: shared delivery line + first-read hint + both job links",
      "AgentCall to 2 workers" in out and "delegate.status {A1}" in out
      and 'call job.get {"job":"J7"}' in out
      and "Open the job thread: J7." in out, out[:120])

gated[:] = []
r = AC._launch({"agent": "A1", "aim": "solo", "stage_only": True}, run_id="S1")
check("C5 stage_only creates without running",
      r.get("ok") and r.get("mode") == "staged"
      and [c[0] for c in gated] == ["job.create"], str(r.get("mode")))

gated[:] = []
r = AC._launch({"agent": "A1", "aim": "now", "wait": True, "timeout_secs": 30},
               run_id="S1")
check("C6 wait:true blocks bounded through the owned job.wait",
      r.get("ok") and r.get("mode") == "waited"
      and ("job.wait",) == tuple(c[0] for c in gated if c[0] == "job.wait")
      and gated[-1][1].get("timeout_secs") == 30, str(r.get("mode")))

gated[:] = []
tools_calls[:] = []
AC._AGENTCALL_KEYS.clear()
import longrun.orchestrate.jobs as _JM
_real_jobs = _JM.JOBS


class _FakeJobs:
    def get(self, jid):
        return {"id": "J7"} if jid == "J7" else {}


_JM.JOBS = _FakeJobs()
try:
    r4 = AC._launch({"agent": "A1", "aim": "once", "idempotency_key": "K1"})
    n1 = len(gated)
    r5 = AC._launch({"agent": "A1", "aim": "once", "idempotency_key": "K1"})
finally:
    _JM.JOBS = _real_jobs
check("C7 same key reuses the launched job, no duplicate",
      r4.get("job") == "J7" and r5.get("reused") is True
      and r5.get("job") == "J7" and len(gated) == n1, "gated=%d->%d" % (n1, len(gated)))

check("C8 refuses: no agents", AC._launch({"aim": "x"}).get("ok") is False)
check("C9 refuses: no aim", AC._launch({"agents": ["A1"]}).get("ok") is False)
check("C10 refuses: wait+stage_only",
      AC._launch({"agents": ["A1"], "aim": "x", "wait": True,
                  "stage_only": True}).get("ok") is False)
check("C11 refuses: non-dict deps",
      AC._launch({"agents": ["A1"], "aim": "x",
                  "deps": ["A1"]}).get("ok") is False)

sent[:] = []
r = AC._steer({"agent": "A1", "message": "hi", "idempotency_key": "K2"}, run_id="S1")
check("C12 steer owned: resolves A1, delivers with key, no tool call",
      r.get("mode") == "steer" and r.get("via") == "agentcall.steer"
      and r.get("message_id") == "M1"
      and sent[-1] == ("sess-A1", "hi", "S1", "K2"), str(sent[-1] if sent else None))

r = AC._read({"agent": "A1"}, run_id="S1")
check("C13 read is owned through the gated delegate engine",
      r.get("agent") == "A1" and r.get("via") == "agentcall.read"
      and gated[-1][0] == "delegate.status"
      and gated[-1][1].get("agent") == "A1", str(gated[-1]))

waited[:] = []
r = AC._wait({"message_id": "M1"}, run_id="S1")
check("C14 wait owned: message_id reads the shared wait registry",
      r.get("via") == "agentcall.wait" and r.get("state") == "done"
      and r.get("reply") == "pong"
      and waited[-1] == ("M1", 180.0), str(waited[-1] if waited else None))
gated[:] = []
r = AC._wait({"job": "J7", "timeout_secs": 30}, run_id="S1")
check("C15 wait routes job to the owned job.wait",
      gated[-1][0] == "job.wait" and gated[-1][1].get("timeout_secs") == 30,
      str(gated[-1]))
check("C16 wait refuses neither/both",
      AC._wait({}, run_id="S1").get("ok") is False
      and AC._wait({"job": "J", "message_id": "M"}).get("ok") is False)

aborted[:] = []
r = AC._stop({"agent": "A1"}, run_id="S1")
check("C17 stop owned: resolves A1, aborts session, reports runs",
      r.get("via") == "agentcall.stop" and r.get("aborted_runs") == ["run-1"]
      and aborted[-1] == "sess-A1", str(aborted[-1] if aborted else None))

check("C18 refuses: steer w/o message, read/stop w/o agent",
      AC._steer({"agent": "A1"}).get("ok") is False
      and AC._read({}).get("ok") is False
      and AC._stop({}).get("ok") is False)
check("C19 refuses: unknown agent",
      AC._steer({"agent": "ghost", "message": "hi"}).get("ok") is False
      and AC._stop({"agent": "ghost"}).get("ok") is False
      and not sent[1:] and not aborted[1:])
check("C20 refuses: agent outside the caller subtree",
      AC._steer({"agent": "A1", "message": "hi"},
                run_id="outsider").get("ok") is False
      and AC._stop({"agent": "A1"}, run_id="outsider").get("ok") is False
      and len(sent) == 1 and len(aborted) == 1)

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
