#!/usr/bin/env python3
"""2be6a0835d74 — sessions.send completion is delivered to the sender.

WHY (operator 2026-12-28): Architect dispatched A2 via sessions.send; A2
finished but no completion ever reached Architect (no job = no handoff
notice), so Architect polled until no_progress. sessions.send must register
the sender as awaiter and, on peer turn finish, deliver a typed handoff
(util.inbox kind="handoff", the job-completion path) to the sender session.

Locked here (stubbed orbit turns, no model):
  A send -> peer finishes -> sender inbox holds ONE handoff with the reply,
    without the test ever calling wait_on (no polling needed).
  B the agentcall door (via != sessions.send) gets NO such handoff.
  C the send result states the completion handoff contract.

Run: python3 tests/acceptance/2be6a0835d74_sessions_send_completion_handoff_to_sender_on_peer_finish.py
"""
import os, sys, tempfile, time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="pin-send-handoff-")
for k, v in {
    "LONGRUN_DATA_DIR": os.path.join(TMP, "data"),
    "LONGRUN_SESSION_INBOX_DIR": os.path.join(TMP, "inbox"),
    "LONGRUN_AGENTS_FILE": os.path.join(TMP, "agents.json"),
    "LONGRUN_SESSIONS_DIR": os.path.join(TMP, "sessions"),
    "LONGRUN_GRAPH_DIR": os.path.join(TMP, "graphs"),
    "LONGRUN_DB": os.path.join(TMP, "events.db"),
    "LONGRUN_CONFIG_DIR": os.path.join(TMP, "cfg"),
    "LONGRUN_JOBS_FILE": os.path.join(TMP, "jobs.json"),
    "LONGRUN_TEAMS_FILE": os.path.join(TMP, "teams.json"),
    "LONGRUN_MESSAGES_DIR": os.path.join(TMP, "messages"),
}.items():
    os.environ[k] = v
for d in ("data", "inbox", "sessions", "graphs", "cfg", "messages"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []
def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail and not ok else ""))

from longrun.core import server as S
from longrun.memory import stores
from longrun.orbit import api as orbit_api
from longrun.util import delivery as DL
from longrun.util import session_inbox as SIB

for sid in ("sess-caller", "sess-caller2", "sess-peer", "sess-peer2"):
    S.get_or_create_session(sid)

FLIP = {}  # orbit job id -> epoch when it reports done
def _fake_dispatch(session, message, model=None, mode="chat", sender=None,
                   subjob=None, sender_session=None):
    return {"ok": True, "jobs": [{"job": "job-" + str(session), "state": "running"}]}
def _fake_status(job_id):
    if time.time() >= FLIP.get(str(job_id), float("inf")):
        return {"state": "done", "ended": time.time()}
    return {"state": "running"}
orbit_api.dispatch_message = _fake_dispatch
orbit_api.job_status = _fake_status

def _peer_reply(sid, text):
    sess = S.load_session(sid) or {}
    msgs = list(sess.get("messages") or [])
    msgs.append({"role": "assistant", "content": text})
    stores.save_session({"id": sid, "messages": msgs})

def _handoffs(sid):
    return [e for e in SIB.events(sid) if e.get("kind") == "handoff"]

# --- A: sessions.send -> peer finishes -> sender gets a typed handoff -------
r = DL.send("sess-peer", "do the thing", from_session="sess-caller",
            via="sessions.send")
mid = r.get("message_id") or ""
check("A1 send accepted (turn mode, token issued)",
      r.get("ok") and r.get("mode") == "turn" and mid.startswith("sess-peer:"), r)
check("C1 send result states the completion-handoff contract",
      "handoff" in (r.get("stdout") or "").lower(), r.get("stdout"))
_peer_reply("sess-peer", "peer result text")
FLIP["job-sess-peer"] = time.time() + 1.0
deadline = time.time() + 15
while time.time() < deadline and not _handoffs("sess-caller"):
    time.sleep(0.2)
hs = _handoffs("sess-caller")
check("A2 sender receives a typed handoff with NO wait_on/polling by sender",
      len(hs) == 1, hs)
if hs:
    body = str(hs[0].get("text") or "")
    check("A3 handoff carries the peer reply and the message_id",
          "peer result text" in body and mid in body, body[:200])
time.sleep(1.5)
check("A4 exactly one handoff (no duplicate delivery)", len(_handoffs("sess-caller")) == 1,
      len(_handoffs("sess-caller")))

# --- B: the agentcall door is unchanged (no sessions.send handoff) ----------
r2 = DL.send("sess-peer2", "other work", from_session="sess-caller2",
             via="agentcall.steer")
_peer_reply("sess-peer2", "peer2 result")
FLIP["job-sess-peer2"] = time.time() + 0.5
time.sleep(3.0)
check("B1 agentcall send produces no sender handoff (tracked door unchanged)",
      r2.get("ok") and not _handoffs("sess-caller2"), _handoffs("sess-caller2"))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
