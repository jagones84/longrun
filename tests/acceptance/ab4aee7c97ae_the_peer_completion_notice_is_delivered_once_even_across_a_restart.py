#!/usr/bin/env python3
"""ab4aee7c97ae — the peer completion notice is delivered ONCE, even across a restart.

Mandate 2027-01-01 (exemplar 3): the `sessions.send` completion notice of
doc-keeper (same message_id) was delivered to Telegram 5 times in 5 hours. Cause:
`handoff_delivered` lived in process memory only (written late if at all), the wait
state never advanced when the in-memory Orbit job was lost to a restart, and boot's
`delivery.resume()` re-armed the watcher for the same record every time.

Locked here:
  A) the completion notice is delivered ONCE; the durable flag is on disk BEFORE
     the delivery (at-most-once, no boot repeat);
  B) after a restart (process memory gone + registry reloaded from disk) the boot
     re-arm SKIPS the already-notified record and a second watcher pass delivers
     nothing;
  C) the wait resolves the peer's DURABLE state (checkpoint + transcript) when the
     Orbit job is gone — and a parked peer is a suspension, never a completion.

Deterministic: temp data home, no model, no network, no server.
Run: python3 tests/acceptance/ab4aee7c97ae_the_peer_completion_notice_is_delivered_once_even_across_a_restart.py
"""
import json
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-notice-once-")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "DATA_DIR", "MESSAGES_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.environ["LONGRUN_" + _k], exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.util import delivery as D  # noqa: E402
from longrun.util import inbox as IB  # noqa: E402
from longrun.core import turnstate as TS  # noqa: E402
from longrun.memory import stores as S  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


NOTICES = []
FLAG_ON_DISK_AT_DELIVERY = []


def _fake_deliver(sid, text, from_session=None, kind=None, sender=None, payload=None):
    """The delivery boundary, stubbed: records the handoff notice and whether the
    durable 'already notified' flag was ALREADY on disk at that exact moment."""
    if kind == "handoff":
        NOTICES.append({"to": sid, "text": text, "payload": payload})
        on_disk = False
        try:
            with open(D.sends_path, encoding="utf-8") as f:
                rec = (json.load(f) or {}).get(str((payload or {}).get("message_id") or ""))
            on_disk = bool((rec or {}).get("handoff_delivered"))
        except Exception:
            on_disk = False
        FLAG_ON_DISK_AT_DELIVERY.append(on_disk)
    return {"ok": True, "mode": "steer", "session": sid, "messages": 0,
            "queue_depth": 1}


IB.deliver = _fake_deliver

MID = "peerP:1:ab"
S.save_session({"id": "peerP", "messages": [
    {"role": "user", "content": "do it"},
    {"role": "assistant", "content": "peer done: the reply"}]})
D.register({"message_id": MID, "session": "peerP", "from_session": "senderS",
            "mode": "turn", "job": None, "before_messages": 0,
            "created": time.time(), "state": "running", "via": "sessions.send"})

# --- C (first): the durable wait resolves the peer's transcript when the Orbit
# job (process memory) is gone.
wres = D.wait_on(MID, timeout_secs=0)
check("C1 after the Orbit job is lost, the wait resolves the peer's DURABLE state",
      wres.get("state") == "done" and "the reply" in str(wres.get("reply") or ""), wres)

# A parked peer is a SUSPENSION: not a completion, never a false notice.
TS.begin("peerParked", started_ts=time.time() - 10.0)
TS.checkpoint("peerParked", state="parked")
D.register({"message_id": "peerParked:2:cd", "session": "peerParked",
            "from_session": "senderS", "mode": "turn", "job": None,
            "before_messages": 0, "created": time.time(), "state": "running"})
wpark = D.wait_on("peerParked:2:cd", timeout_secs=0)
check("C2 a parked peer is a suspension (still running), never a completion",
      wpark.get("ok") is True and wpark.get("state") == "running", wpark)
TS.drop("peerParked")

# --- A: the watcher delivers ONE completion notice, flag durable BEFORE delivery
D._watch_send(MID)
check("A1 exactly ONE completion notice was delivered", len(NOTICES) == 1, NOTICES)
check("A2 the durable flag was on disk BEFORE the notice left (at-most-once)",
      FLAG_ON_DISK_AT_DELIVERY == [True], FLAG_ON_DISK_AT_DELIVERY)
with open(D.sends_path, encoding="utf-8") as f:
    _disk = (json.load(f) or {}).get(MID) or {}
check("A3 the durable registry carries handoff_delivered=true",
      _disk.get("handoff_delivered") is True, _disk)

# --- B: a RESTART does not re-notify -------------------------------------------
D.SENDS.clear()                         # process memory is gone
D._WATCHING.clear()
_armed = []
_orig_sw = D.start_watcher
D.start_watcher = lambda mid: (_armed.append(mid), True)[1]
try:
    D.resume()                          # boot re-arm from the durable registry
finally:
    D.start_watcher = _orig_sw
check("B1 boot's resume() does NOT re-arm an already-notified record",
      MID not in _armed, (_armed, list(D.SENDS)))
D._watch_send(MID)                      # a second watcher pass after the restart
check("B2 the same message_id is never notified a second time after a restart",
      len(NOTICES) == 1, NOTICES)

print("\nab4aee7c97ae: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
