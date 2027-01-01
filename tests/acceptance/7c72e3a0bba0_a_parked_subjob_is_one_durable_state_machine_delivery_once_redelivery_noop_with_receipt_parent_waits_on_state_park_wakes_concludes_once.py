#!/usr/bin/env python3
"""7c72e3a0bba0 — a parked subjob is ONE durable state machine (one entity, one truth).

Mandate 2027-01-01 (operator order 19:49, exemplars J34.1 / J37.1): the receiver
parks while the subjob is open, its turn closes, the parent's job engine sees no
conclusion and re-delivers: J34.1 went out 9 times in 32 minutes with ZERO
duplicate receipts, because the delivery receipt lived as long as the owning
process (a restart reaped it) and the park was invisible to the subjob machine.

Locked here:
  A) the subjob row carries the ONE canonical state machine (delivered -> working
     <-> parked/waiting -> done|failed); park is a recorded STATE, open, never a
     closure; every transition is in the row's durable history;
  B) ONE real delivery of the open unit; while it is parked ANY redelivery from
     any door (even after the owner pid died / the process restarted) is a no-op
     with a durable receipt and hands back the ORIGINAL message_id;
  C) the sender WAITS on the durable state (the wait resolves the subjob state,
     never "peer job is no longer tracked" for a team job id), and a parked
     subjob is still suspended — not a completion;
  D) when the parked turn wakes and finishes, the subjob concludes ONCE through
     the SAME transition writer; a second conclusion pass is a no-op; the wait
     then returns DONE with the result;
  E) delegate.status reads the same vocabulary (parked is exposed, not guessed).

Deterministic: temp data home, stubbed delivery, no model, no network, no server.
Run: python3 tests/acceptance/7c72e3a0bba0_a_parked_subjob_is_one_durable_state_machine_delivery_once_redelivery_noop_with_receipt_parent_waits_on_state_park_wakes_concludes_once.py
"""
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-one-state-")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "DATA_DIR", "GRAPH_DIR", "RUNS_DIR",
           "THREADS_DIR", "EDITS_DIR", "ROLES_DIR", "COSTS_DIR", "MESSAGES_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.environ["LONGRUN_" + _k], exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_PRICES_FILE"] = os.path.join(TMP, "prices.json")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.orchestrate import jobs as J  # noqa: E402
from longrun.orchestrate import receipts as R  # noqa: E402
from longrun.util import delivery as D  # noqa: E402
from longrun.util import inbox as IB  # noqa: E402
from longrun.core import turnstate as TS  # noqa: E402
from longrun.memory import stores as S  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


CALLS = []


def _fake_deliver(sid, text, from_session=None, kind=None, sender=None, payload=None):
    CALLS.append({"session": sid, "text": text, "from": from_session})
    return {"ok": True, "mode": "steer", "session": sid, "messages": 0,
            "queue_depth": len(CALLS)}


IB.deliver = _fake_deliver

JID, SUB, AID, SID = "J34", "J34.1", "A9", "childSID"

# --- seed: the subjob is OPEN (delivered and running in the job store) ---------
J.write_json(J.JOBS_FILE, {"jobs": {JID: {
    "id": JID, "status": "running", "coordinator": "A1", "agents": [AID],
    "subjobs": {SUB: {"id": SUB, "agent": AID, "status": "running"}}}}, "seq": 34})
J.write_json(R.DISPATCH_RECEIPT, {})

# --- A: the ONE machine exists in its ONE home --------------------------------
check("A1 canonical vocabulary (delivered/working/parked/waiting/done/failed)",
      all(x in R.STATE_OPEN for x in ("delivered", "working", "parked", "waiting"))
      and R.STATE_TERMINAL == ("done", "failed"))
check("A0 the machine is a recorded history, not an implied status",
      R.subjob_state(JID, SUB) == "working"
      and hasattr(R, "subjob_transition") and hasattr(R, "apply_transition"))

# --- B: ONE real delivery; redelivery after a restart is a no-op with receipt --
r1 = D.send("sX", "do J34.1", from_session="parent", via="sessions.send",
            job=JID, subjob=SUB)
m1 = r1.get("message_id")
check("B1 the FIRST delivery of the open subjob is real",
      r1.get("ok") is True and not r1.get("duplicate") and len(CALLS) == 1, r1)

# The receiver PARKS: the subjob state machine records the suspension.
R.subjob_transition(JID, SUB, "parked", "turn parked at shutdown boundary")
TS.begin(SID, started_ts=time.time() - 5.0)
TS.checkpoint(SID, state="parked")
parked_row = R.subjob_snapshot(JID, SUB)
check("A2 park is a STATE on the durable subjob row (open, not closed)",
      parked_row.get("status") == "parked" and R.subjob_state(JID, SUB) == "parked"
      and R.subjob_is_open(JID, SUB) is True, parked_row)
check("A3 the transition is recorded in the row's durable history",
      any(t.get("state") == "parked" and t.get("event")
          for t in (parked_row.get("transitions") or [])), parked_row)

# A RESTART: process memory is gone AND the old receipt owner pid is dead.
J.write_json(R.DISPATCH_RECEIPT, {"%s/%s/1" % (JID, SUB): {
    "pid": 99999999, "ts": 1.0, "jid": JID, "subjob": SUB, "attempt": 1}})
D.SENDS.clear()

r2 = D.send("sX", "do J34.1 (parent retry)", from_session="parent",
            via="sessions.send", job=JID, subjob=SUB)
check("B2 after a restart the redelivery is a NO-OP with the durable receipt "
      "(owner pid dead does NOT free an open subjob)",
      bool(r2.get("duplicate")) and r2.get("ok") is True and len(CALLS) == 1, r2)
check("B3 the duplicate names the unit and hands back the ORIGINAL message_id",
      r2.get("job") == JID and r2.get("subjob") == SUB
      and r2.get("message_id") == m1, (r2, m1))
r3 = D.send("sX", "do J34.1 (other door)", from_session="A2",
            via="agentcall.steer", job=JID, subjob=SUB)
check("B4 another door gets the same refusal (ONE receipt, every door)",
      bool(r3.get("duplicate")) and len(CALLS) == 1, r3)

# --- C: the sender WAITS on the durable state ---------------------------------
w = D.wait_on(m1, timeout_secs=0)
check("C1 the wait resolves the subjob's durable state (never 'no longer tracked')",
      w.get("ok") is True and w.get("state") == "running"
      and "no longer tracked" not in str(w.get("error") or ""), w)
check("C2 a PARKED subjob is a suspension, not a completion notice",
      w.get("state") not in ("done", "error"), w)
units = R.subjob_units(AID)
check("E1 delegate's unit read carries the ONE canonical state",
      bool(units) and units[0].get("state") == "parked"
      and units[0].get("status") == "parked", units)

# --- D: the park WAKES; the subjob concludes ONCE ------------------------------
TS.drop(SID)                       # the resumed turn finished (checkpoint closed)
S.save_session({"id": SID, "messages": [
    {"role": "user", "content": "do J34.1", "meta": {"subjob": SUB}},
    {"role": "assistant", "content": "J34.1 finished.\nSTATUS: DONE"}]})

R.watch_parked_subjob(JID, AID, SID, SUB)
done_row = R.subjob_snapshot(JID, SUB)
_n_hist = len(done_row.get("transitions") or [])
check("D1 the resumed turn concludes the subjob DONE",
      done_row.get("status") == "done" and R.subjob_state(JID, SUB) == "done"
      and "STATUS: DONE" in str(done_row.get("result") or ""), done_row)
R.watch_parked_subjob(JID, AID, SID, SUB)     # a second pass must be a no-op
again = R.subjob_snapshot(JID, SUB)
check("D2 the conclusion happens ONCE (a second pass writes nothing)",
      len(again.get("transitions") or []) == _n_hist, again)
w2 = D.wait_on(m1, timeout_secs=0)
check("D3 the waiting sender now reads DONE with the result, from the state",
      w2.get("ok") is True and w2.get("state") == "done"
      and "STATUS: DONE" in str(w2.get("reply") or ""), w2)
check("D4 a terminal subjob is no longer open (its unit may be re-run)",
      R.subjob_is_open(JID, SUB) is False)

# --- F: a re-dispatch mints fresh pending rows; an OPEN entity keeps its state --
_fake_job = {"subjobs": {"J9.1": {"id": "J9.1", "status": "parked", "agent": "A9"}}}
R.merge_plan_subjobs(_fake_job, {"J9.1": {"id": "J9.1", "status": "pending",
                                          "agent": "A9"}})
check("F1 merge_plan_subjobs preserves an OPEN (parked) row on re-dispatch",
      _fake_job["subjobs"]["J9.1"]["status"] == "parked", _fake_job)
_fake_done = {"subjobs": {"J9.1": {"id": "J9.1", "status": "done", "agent": "A9"}}}
R.merge_plan_subjobs(_fake_done, {"J9.1": {"id": "J9.1", "status": "pending",
                                           "agent": "A9"}})
check("F2 a TERMINAL row is replaced (a genuine re-run still runs)",
      _fake_done["subjobs"]["J9.1"]["status"] == "pending", _fake_done)

print("\n7c72e3a0bba0: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
