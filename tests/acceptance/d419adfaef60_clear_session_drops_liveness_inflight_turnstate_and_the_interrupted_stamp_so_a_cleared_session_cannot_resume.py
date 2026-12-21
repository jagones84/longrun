#!/usr/bin/env python3
"""d419adfaef60 — clear session drops liveness inflight turnstate and the interrupted stamp so a cleared session cannot resume

WHY (autodebug 20261219-1545, the clear-side half left open by the 2026-12-20
staleness fix): on 2026-12-19 the 15:43:50 restart injected a phantom
`[Harness restart]` notice into session `telegram`, cleared at 14:31 and idle
since — a liveness mark for the cleared session had survived `session.cleared`,
so restart-recovery treated a stale record as a turn in flight. The 2026-12-20
fix bounded recovery by staleness, but the CLEAR path itself dropped none of
the three liveness registries: the `interrupted` stamp stayed in the saved
document, the inflight record stayed in `inflight_turns.json`, and the durable
turn checkpoint stayed on disk.

PIN: `stores.clear_session` must drop ALL THREE — the stamp (popped from the
document before the save), the inflight record (`inflight.end`) and the turn
checkpoint (`turnstate.drop`) — so `inflight.recover()` at the next boot has
nothing left to resume for the cleared session.

Run: python3 tests/acceptance/d419adfaef60_clear_session_drops_liveness_inflight_turnstate_and_the_interrupted_stamp_so_a_cleared_session_cannot_resume.py
"""
import os
import shutil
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


# Isolated stores: the pin must never write into the operator's live data.
_tmp = tempfile.mkdtemp(prefix="pin-clear-liveness-")
_sess_dir = os.path.join(_tmp, "sessions")
os.makedirs(_sess_dir)
from longrun.core import inflight, turnstate
from longrun.memory import stores
from longrun.util import paths as _paths

_saved = (stores.SESSIONS_DIR, _paths.SESSIONS_DIR,
          inflight.INFLIGHT, inflight.STOP_MARK, turnstate._DIR)
stores.SESSIONS_DIR = _sess_dir
_paths.SESSIONS_DIR = _sess_dir
inflight.INFLIGHT = os.path.join(_tmp, "inflight_turns.json")
inflight.STOP_MARK = os.path.join(_tmp, "last_stop.json")
turnstate._DIR = os.path.join(_tmp, "turnstate")
SID = "pin-clear-liveness"
try:
    # A session that died mid-turn on every registry at once: an `interrupted`
    # stamp in the document, an inflight record, a durable turn checkpoint.
    sess = {"id": SID,
            "messages": [{"role": "user", "text": "hi", "ts": 1}],
            "tool_cards": [], "injects": [],
            "interrupted": {"at": time.time(), "reason": "sigterm"}}
    stores.save_session(sess)
    inflight.begin(SID)
    turnstate.park(SID)
    check("setup: stamp in the document",
          bool((stores.load_session(SID) or {}).get("interrupted")))
    check("setup: inflight record present", SID in inflight.snapshot())
    check("setup: turn checkpoint live", turnstate.live(SID))

    got = stores.clear_session(SID)
    check("clear_session returns the session", got is not None)
    check("messages wiped", got.get("messages") == [])
    check("interrupted stamp dropped from the document",
          "interrupted" not in (stores.load_session(SID) or {}),
          "doc=%r" % ((stores.load_session(SID) or {}).get("interrupted"),))
    check("inflight record dropped", SID not in inflight.snapshot(),
          "snapshot=%r" % (inflight.snapshot(),))
    check("turn checkpoint dropped", turnstate.load(SID) is None
          and SID not in turnstate.resumable())

    delivered = []
    out = inflight.recover(load=stores.load_session,
                           active=lambda sid: False,
                           deliver=lambda *a, **k: delivered.append(a),
                           clear_after=False)
    check("recover() has nothing to resume for the cleared session",
          SID not in out.get("running", []) and SID not in out.get("resumed", [])
          and not delivered,
          "out=%r delivered=%r" % (out, delivered))
finally:
    (stores.SESSIONS_DIR, _paths.SESSIONS_DIR,
     inflight.INFLIGHT, inflight.STOP_MARK, turnstate._DIR) = _saved
    stores._SESSION_SUMMARY_CACHE.clear()
    shutil.rmtree(_tmp, ignore_errors=True)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
