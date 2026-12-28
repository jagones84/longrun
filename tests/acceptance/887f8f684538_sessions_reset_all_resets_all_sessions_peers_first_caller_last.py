#!/usr/bin/env python3
"""887f8f684538 — sessions.reset_all resets all managed peers; caller excluded (2026-12-28).

WHY (measured 2026-12-27, session architect): the operator asked to "reset
all sessions"; doing it by hand needed 18 separate `sessions.reset` calls and
the caller's own session could not be reset from inside its own turn without
stalling/loops. `sessions.reset_all` is the ADDITION that does it in one
call: enumerate every session, reset peers first, the CALLER's own session
LAST (so the result is built before its turn is aborted), report per-session
refusals/failures instead of stopping at the first one. Single-session
`sessions.reset` keeps its exact behaviour.

  A1 sessions.reset_all is registered (guidance + native priority)
  A2 peers reset before the caller, caller LAST
  A3 a session outside the caller's line is skipped/refused, not reset
  A4 every managed session's transcript is actually cleared
  A5 a per-session failure is reported and does not stop the others
  A6 single sessions.reset still works unchanged

Deterministic: no model, no network, no server (clear_session is recorded,
server.list_sessions is stubbed to the fixture rows).
"""
import json
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-resetall-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR",
           "GRAPH_DIR", "ROLES_DIR", "COSTS_DIR", "THREADS_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
sys.path.insert(0, os.path.join(REPO, "src"))

ROOT_SID, MID_SID, LOW_SID, OTHER_SID = (
    "111111111111", "222222222222", "333333333333", "444444444444")
with open(os.environ["LONGRUN_AGENTS_FILE"], "w", encoding="utf-8") as fh:
    json.dump({"agents": {
        ROOT_SID: {"id": "A1", "n": 1, "kind": "org", "session": ROOT_SID,
                   "name": "Root", "reports_to": None},
        MID_SID: {"id": "A2", "n": 2, "kind": "org", "session": MID_SID,
                  "name": "Mid", "reports_to": "A1"},
        LOW_SID: {"id": "A3", "n": 3, "kind": "org", "session": LOW_SID,
                  "name": "Low", "reports_to": "A2"},
        OTHER_SID: {"id": "A4", "n": 4, "kind": "org", "session": OTHER_SID,
                    "name": "Other", "reports_to": None},
    }, "seq": 4}, fh)

from longrun.core import server as _srv  # noqa: E402
from longrun.memory import stores  # noqa: E402
from longrun.tools import tools as T  # noqa: E402
from longrun.tools import registry as R  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def _mk(sid):
    stores.save_session({"id": sid, "title": "t-" + sid[:4],
                         "messages": [{"role": "user", "content": "work" * 20},
                                      {"role": "assistant", "content": "ok"}]})


for _sid in (ROOT_SID, MID_SID, LOW_SID, OTHER_SID):
    _mk(_sid)

# --- A1 registration ---------------------------------------------------------
check("A1a guidance carries sessions.reset_all",
      "sessions.reset_all" in getattr(R, "_SUBTOOL_GUIDANCE", {}),
      list(getattr(R, "_SUBTOOL_GUIDANCE", {}))[:3])
check("A1b native priority carries sessions.reset_all (reachable natively)",
      "sessions.reset_all" in getattr(R, "_NATIVE_PRIORITY", ()),
      getattr(R, "_NATIVE_PRIORITY", ())[-5:])

# --- A2/A3/A4 order, skip, effect -------------------------------------------
CALLS = []
_real_clear = stores.clear_session


def _recording_clear(sid, from_turn=False):
    CALLS.append((sid, bool(from_turn)))
    return _real_clear(sid, from_turn=from_turn)


stores.clear_session = _recording_clear
_orig_list = _srv.list_sessions
_srv.list_sessions = lambda: [{"id": s} for s in
                              (ROOT_SID, MID_SID, LOW_SID, OTHER_SID)]
try:
    out = T._sessions({"action": "reset_all"}, ROOT_SID)
finally:
    stores.clear_session = _real_clear
    _srv.list_sessions = _orig_list

order = [c[0] for c in CALLS]
check("A2 caller excluded (skipped_self), peers reset",
      ROOT_SID not in order and set(order) == {MID_SID, LOW_SID}
      and out.get("skipped_self") == ROOT_SID,
      (order, out))
check("A2b caller never cleared, peers cleared from_turn=False",
      ROOT_SID not in dict(CALLS)
      and dict(CALLS).get(MID_SID) is False
      and dict(CALLS).get(LOW_SID) is False, CALLS)
skipped = [s.get("session") for s in (out.get("skipped") or [])]
check("A3 sideways session skipped/refused, not reset",
      OTHER_SID in skipped and OTHER_SID not in order, (skipped, order, out))
check("A4a managed transcripts actually cleared",
      not (stores.load_session(MID_SID) or {}).get("messages")
      and not (stores.load_session(LOW_SID) or {}).get("messages")
      and bool((stores.load_session(ROOT_SID) or {}).get("messages")),
      [(s, (stores.load_session(s) or {}).get("messages")) for s in
       (ROOT_SID, MID_SID, LOW_SID)])
check("A4b skipped session keeps its transcript",
      bool((stores.load_session(OTHER_SID) or {}).get("messages")))
check("A4c result reports reset/skipped counts",
      out.get("ok") is True and out.get("count") == 2
      and set(out.get("reset") or []) == {MID_SID, LOW_SID}
      and not out.get("failures"), out)

# --- A5 per-session failure reported, others still reset ---------------------
for _sid in (ROOT_SID, MID_SID, LOW_SID):
    _mk(_sid)
CALLS.clear()


def _flaky_clear(sid, from_turn=False):
    CALLS.append(sid)
    if sid == MID_SID:
        return None
    return _real_clear(sid, from_turn=from_turn)


stores.clear_session = _flaky_clear
_srv.list_sessions = lambda: [{"id": s} for s in (ROOT_SID, MID_SID, LOW_SID)]
try:
    out2 = T._sessions({"action": "reset_all"}, ROOT_SID)
finally:
    stores.clear_session = _real_clear
    _srv.list_sessions = _orig_list

failed = [f.get("session") for f in (out2.get("failures") or [])]
check("A5 failure for MID reported, LOW still reset, caller excluded",
      failed == [MID_SID] and set(out2.get("reset") or []) == {LOW_SID}
      and ROOT_SID not in CALLS and out2.get("skipped_self") == ROOT_SID and out2.get("ok") is False,
      (failed, out2, CALLS))

# --- A6 single reset unchanged ----------------------------------------------
_mk(LOW_SID)
out3 = T._sessions({"action": "reset", "session": LOW_SID}, ROOT_SID)
check("A6 sessions.reset on one session still works",
      out3.get("ok") is True
      and not (stores.load_session(LOW_SID) or {}).get("messages"), out3)

print("---")
print("%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
