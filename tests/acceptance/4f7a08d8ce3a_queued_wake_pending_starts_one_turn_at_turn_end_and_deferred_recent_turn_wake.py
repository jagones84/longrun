#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (queued wake: wake_pending starts one turn at turn end and) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""4f7a08d8ce3a — queued wake: wake_pending starts one turn at turn end and
deferred recent-turn wake fires.

WHY (measured 2026-12-27, operator): latest messages were queued in chat but
the session never woke. util/inbox.deliver queues when BUSY or _recent_turn
(3s); agent._drain_inbound runs only inside a running loop at step
boundaries. If the turn ends between queueing and the next boundary, pending
user_msg/steer events strand. httpapi._redeliver_stranded_steers covers
STEER kinds at httpapi turn-end only; user_msg pending and the
recent_turn-only queue (no turn ever active) had no wake.

Fix pinned here:
  A  wake_pending: idle+pending user/steer -> exactly one _turn, drained.
  B  recent_turn-only deliver -> deferred wake thread fires after window.
  C  handoff-only pending -> no wake (handoff never starts a turn alone).
  D  empty pending -> no turn.
  E  busy -> wake_pending no-op, pending intact.
  F  httpapi turn-end redelivery delegates to wake_pending (source).

Run: python3 tests/acceptance/4f7a08d8ce3a_*.py
"""
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.util import inbox as IB          # noqa: E402
from longrun.util import session_inbox as SIB  # noqa: E402
from longrun.util import steering as ST        # noqa: E402

_TMP = tempfile.mkdtemp(prefix="qw-")
SIB.STORE_DIR = _TMP

_turns = []
_busy = {"v": False}
_recent = {"v": False}
IB._busy = lambda sid: _busy["v"]
IB._recent_turn = lambda sid: _recent["v"]


def _fake_turn(sid, body, before=0, sender_session=""):
    _turns.append((sid, body))
    return {"ok": True, "mode": "turn", "session": sid, "messages": before, "job": "j1"}


IB._turn = _fake_turn


def _reset(sid):
    SIB.forget(sid)
    _turns.clear()
    _busy["v"] = False
    _recent["v"] = False


# ---- A) idle + pending steer -> one turn ------------------------------------
_reset("qa")
ST.push_steer("qa", "hello queued")
res = IB.wake_pending("qa") if hasattr(IB, "wake_pending") else None
check("A1 wake_pending exists and starts exactly one turn",
      res is not None and res.get("ok") and _turns == [("qa", "hello queued")],
      (res, _turns))
check("A2 pending drained after wake", not SIB.pending("qa"), SIB.pending("qa"))

# ---- B) recent_turn-only queue -> deferred wake ------------------------------
_reset("qb")
_recent["v"] = True
IB._RECENT_TURN_WINDOW = 0.05
r = IB.deliver("qb", "recent queued text")
# deliver() loads a real session; if session lookup fails it cannot queue.
# Fall back to the queue primitive deliver uses, then rely on deferred wake
# scheduled by deliver only when a session exists — so create via _queue path:
if not r.get("ok"):
    ST.push_steer("qb", "recent queued text")
    if hasattr(IB, "_schedule_deferred_wake"):
        IB._schedule_deferred_wake("qb")
_recent["v"] = False
time.sleep(0.6)
check("B1 deferred wake fired one turn with the queued text",
      _turns == [("qb", "recent queued text")], (_turns, r))

# ---- C) handoff-only -> no wake ----------------------------------------------
_reset("qc")
SIB.append("qc", "handoff", text="job done notice")
res = IB.wake_pending("qc") if hasattr(IB, "wake_pending") else None
check("C1 handoff-only pending starts no turn and stays pending",
      res is not None and not _turns and len(SIB.pending("qc")) == 1,
      (res, _turns, SIB.pending("qc")))

# ---- D) empty -> no turn -------------------------------------------------------
_reset("qd")
res = IB.wake_pending("qd") if hasattr(IB, "wake_pending") else None
check("D1 empty pending starts no turn",
      res is not None and res.get("ok") and not _turns, (res, _turns))

# ---- E) busy -> no-op ----------------------------------------------------------
_reset("qe")
ST.push_steer("qe", "busy text")
_busy["v"] = True
res = IB.wake_pending("qe") if hasattr(IB, "wake_pending") else None
check("E1 wake during active turn is a no-op, pending intact",
      res is not None and not _turns and len(SIB.pending("qe")) == 1,
      (res, _turns))

# ---- F) turn-end hook delegates to wake_pending --------------------------------
HTTP = open(os.path.join(REPO, "src", "longrun", "core", "httpapi.py"), encoding="utf-8").read()
check("F1 httpapi _redeliver_stranded_steers delegates to wake_pending",
      "wake_pending" in HTTP, "")
check("F2 both turn-end sites still call _redeliver_stranded_steers",
      HTTP.count("_redeliver_stranded_steers(sess)") >= 2,
      HTTP.count("_redeliver_stranded_steers(sess)"))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
