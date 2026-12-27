#!/usr/bin/env python3
"""3cd6d1b7568f — a job completion is delivered as a typed `handoff` event, drained as an observation.

WHY (orchestrator protocol W3, 2026-12-23): a finished job used to tell its
assigner through `util.inbox.deliver` with NO type — the notice became an untyped
steer (a user bubble) when the session was busy, or an untyped turn when idle, so
the completion had no typed record and could render as a fake user message. W3
makes the completion a TYPED `handoff` event in the origin session's inbox: BUSY
appends a `pending` event the loop drains and renders as an OBSERVATION (never a
user bubble); IDLE starts the turn AND leaves an `applied` record, so the ledger
shows the handoff without the loop re-injecting it.

Deterministic and offline: the delivery rule runs against an isolated inbox dir
with the server turn-start stubbed; the job/drain contracts are read as source.

Run: python3 tests/acceptance/3cd6d1b7568f_a_job_completion_is_delivered_as_a_typed_handoff_event_drained_as_an_observation.py
"""
import io
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="longrun-v3cd6-")
os.environ["LONGRUN_SESSION_INBOX_DIR"] = os.path.join(TMP, "session_inbox")
os.environ.setdefault("LONGRUN_DATA_DIR", os.path.join(TMP, "data"))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(rel):
    with io.open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


from longrun.core import server as srv  # noqa: E402
from longrun.util import inbox  # noqa: E402
from longrun.util import session_inbox as _sib  # noqa: E402

# ---- A: a typed, non-steer event is recognised -------------------------------
check("A1 `handoff` is a typed event, `user_msg` and a steer kind are not",
      inbox._typed_event("handoff") is True
      and inbox._typed_event("user_msg") is False
      and inbox._typed_event("steer_add") is False
      and inbox._typed_event("steer_redirect") is False
      and inbox._typed_event(None) is False)

# Stub the server-side turn start so the rule runs offline.
srv.load_session = lambda sid: {"id": sid, "messages": []}

# ---- B: BUSY -> ONE pending handoff event, mode=handoff ----------------------
SID_BUSY = "w3-busy"
inbox._busy = lambda sid: True
inbox._recent_turn = lambda sid: False
r = inbox.deliver(SID_BUSY, "job J1 done: marker LT-S4", kind="handoff",
                  sender={"type": "job", "id": "J1"}, payload={"job": "J1"})
evs = _sib.events(SID_BUSY)
check("B1 a BUSY session gets ONE pending handoff event",
      len(evs) == 1 and evs[0].get("kind") == "handoff"
      and evs[0].get("state") == "pending", evs)
check("B2 the delivery reports mode=handoff", r.get("mode") == "handoff"
      and r.get("ok") is True, r)
check("B3 the job id travels WITH the event (sender + payload)",
      (evs[0].get("sender") or {}).get("id") == "J1"
      and (evs[0].get("payload") or {}).get("job") == "J1", evs[0])

# ---- C: IDLE -> a real turn PLUS one applied (record-only) handoff event -----
SID_IDLE = "w3-idle"
inbox._busy = lambda sid: False
inbox._recent_turn = lambda sid: False
inbox._mark_turn = lambda sid: None
turns = []
inbox._turn = lambda sid, body, before: (turns.append((sid, body))
                                         or {"ok": True, "mode": "turn",
                                             "session": sid, "messages": before})
r = inbox.deliver(SID_IDLE, "job J2 done: marker LT-S4b", kind="handoff")
evs = _sib.events(SID_IDLE)
check("C1 an IDLE session still gets a real turn",
      r.get("mode") == "turn" and turns and turns[0][0] == SID_IDLE, (r, turns))
check("C2 ... and ONE APPLIED handoff record (never re-drained)",
      len(evs) == 1 and evs[0].get("kind") == "handoff"
      and evs[0].get("state") == "applied", evs)
check("C3 the applied record is invisible to the loop's drain",
      _sib.pending(SID_IDLE) == [])

# ---- D: the untyped path is unchanged ---------------------------------------
SID_STEER = "w3-steer"
pushed = []
inbox._busy = lambda sid: True
inbox._recent_turn = lambda sid: False
from longrun.util import steering  # noqa: E402
_orig_push = steering.push_steer
steering.push_steer = lambda sid, text, steer_id=None, kind="steer_add", sender=None: (
    pushed.append((sid, text, kind)) or 1)
r = inbox.deliver(SID_STEER, "hello", kind=None)
check("D1 a busy untyped delivery still queues a steer (kind default)",
      r.get("mode") == "steer" and pushed and pushed[0][2] == "steer_add", (r, pushed))
steering.push_steer = _orig_push

# ---- E: the job notifier delivers the typed handoff -------------------------
JOBS = _read("src/longrun/orchestrate/jobs.py")
check("E1 _notify delivers kind=handoff with the job id as sender",
      'kind="handoff"' in JOBS
      and 'sender={"type": "job", "id": str(jid)}' in JOBS
      and '{"job": str(jid), "status": job.get("status")' in JOBS
      and "payload=_payload" in JOBS)

# ---- F: the loop drains a handoff as an OBSERVATION -------------------------
AGENT = _read("src/longrun/agent/agent.py")
DRAIN = AGENT.split("def _drain_inbound", 1)[1].split("\ndef ", 1)[0]
check("F1 the boundary drain renders a handoff as an observation, not a user turn",
      'if kind == "handoff":' in DRAIN and '"observation")' in DRAIN)

import shutil  # noqa: E402
shutil.rmtree(TMP, ignore_errors=True)
print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
