#!/usr/bin/env python3
"""6086e78bd1dd — the restart drain has a true overall deadline: a wedged turn
can never block the exit forever, and the exit names the live turns it leaves.

WHY (design brief — requirement / boundary / I/O entry / invariant / seam):

- Requirement: `_drain_and_exit` (core/restart.py) looped `while True:
  wait_idle(chunk)` forever and the SIGTERM handler looped
  `while not wait_idle(5.0)` forever — the idle wait (1800) was only a poll
  slice, so a turn that never reaches a park boundary blocked every exit;
  only the service manager's SIGKILL escaped. The drain now has a true
  overall deadline; past it the process exits anyway and durable checkpoint
  resume (`inflight.recover`, pin 86a46c73cd19) continues the live turns.
  Fast drains are unchanged: exit as soon as the set is idle.
- Boundary: restart.py owns the deadline; the value is the SHUTDOWN budget
  (`shutdown_budget_secs`: env `LONGRUN_SHUTDOWN_BUDGET` >
  `runtime.shutdown_budget_secs` > `DEFAULT_SHUTDOWN_BUDGET`, capped at
  `_SHUTDOWN_BUDGET_MAX`). 2026-12-26: the deadline is the STOP budget, not
  the 1800 s idle wait — a stop phase stretching to half an hour was the
  measured defect. No new knob, no literal. httpapi's SIGTERM handler
  mirrors the same value via `restart.shutdown_budget_secs` — one home for
  the rule.
- I/O entry: unchanged — the drain still runs in its own thread and the
  signal handler still loops wait_idle slices; the deadline is a monotonic
  VALUE read once at drain start, not a second timer process.
- Invariant: never kill a live turn silently — a deadline exit logs the
  still-live turn ids (`harness.restart_deadline_exceeded` + `forced=True`
  on `harness.restart_executed`) so boot resume names them; `inflight.recover`
  re-enters them by session id.
- Test seam: `_arm_exit` replaced by a flag (the process survives), `ledger`
  captured in memory, fake in-flight set via the real `inflight.begin/end`,
  small env deadline. Deterministic: no model, no network, no server.

Covers: (A) wedged turn — drain exits ~at the deadline with live ids logged;
(B) fast drain — exits immediately when idle, no deadline ledger, forced False;
(C) resume names the left-behind turn (turnstate live -> deferred, same sid);
(D) httpapi SIGTERM handler reads the same deadline (source pin).

Run: python3 tests/acceptance/6086e78bd1dd_restart_drain_deadline_exits_anyway_with_wedged_turn_and_logs_live_turns.py
"""
import json
import os
import sys
import tempfile
import threading
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
TMP = tempfile.mkdtemp(prefix="sf-drain-deadline-")
DATA = os.path.join(TMP, "data")
os.makedirs(DATA, exist_ok=True)
os.environ["LONGRUN_DATA_DIR"] = DATA
sys.path.insert(0, SRC)

from longrun.core import inflight, restart, shutdown, turnstate  # noqa: E402
from longrun.memory import stores  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


armed = []
ledger = []
_real_arm = restart._arm_exit
_real_ledger = restart.ledger
restart._arm_exit = lambda *a, **k: armed.append(True)
restart.ledger = lambda kind, **fields: ledger.append((kind, fields))
real_drain = restart._drain_and_exit

# turnstate checkpoints live in their own temp dir (never the live data home)
turnstate._DIR = os.path.join(TMP, "turnstate")


def _kinds():
    return [k for k, _ in ledger]


def _fields(kind):
    return [f for k, f in ledger if k == kind]


try:
    # --- A: a wedged turn cannot block the exit past the deadline ----------
    inflight.begin("wedged")
    armed.clear()
    ledger.clear()
    shutdown.reset_requested()
    os.environ["LONGRUN_SHUTDOWN_BUDGET"] = "0.3"
    t0 = time.monotonic()
    _t = threading.Thread(target=lambda: real_drain("p", "me", 0.05),
                          daemon=True)
    _t.start()
    _t.join(timeout=5.0)
    elapsed = time.monotonic() - t0
    check("A1 drain exits by the deadline with a wedged turn",
          armed == [True] and not _t.is_alive()
          and 0.2 <= elapsed < 3.0, (armed, elapsed, _t.is_alive()))
    dl = _fields("harness.restart_deadline_exceeded")
    check("A2 the deadline exit logs the still-live turn ids",
          len(dl) == 1 and dl[0].get("live") == ["wedged"], ledger)
    ex = _fields("harness.restart_executed")
    check("A3 the deadline exit is marked forced=True with live ids",
          len(ex) == 1 and ex[0].get("forced") is True
          and ex[0].get("live") == ["wedged"], ledger)
    inflight.end("wedged")
    shutdown.reset_requested()

    # --- B: a fast (idle) drain is unchanged — no deadline path -------------
    armed.clear()
    ledger.clear()
    shutdown.reset_requested()
    os.environ["LONGRUN_SHUTDOWN_BUDGET"] = "60"
    t0 = time.monotonic()
    real_drain("p", "me", 5.0)
    elapsed = time.monotonic() - t0
    check("B1 an idle drain exits immediately",
          armed == [True] and elapsed < 2.0, (armed, elapsed))
    ex = _fields("harness.restart_executed")
    check("B2 an idle drain is marked forced=False, no deadline ledger",
          len(ex) == 1 and ex[0].get("forced") is False
          and "harness.restart_deadline_exceeded" not in _kinds(),
          ledger)
    shutdown.reset_requested()

    # --- C: resume names the turn a deadline exit left behind --------------
    sid = "wedged"
    os.makedirs(stores.SESSIONS_DIR, exist_ok=True)
    with open(os.path.join(stores.SESSIONS_DIR, sid + ".json"), "w",
              encoding="utf-8") as fh:
        json.dump({"id": sid, "messages": []}, fh)
    turnstate.begin(sid)
    turnstate.park(sid)
    ticket = {"session_id": sid, "reason": "deadline", "ts": 0}
    with open(os.path.join(DATA, restart.TICKET_NAME), "w",
              encoding="utf-8") as fh:
        json.dump(ticket, fh)
    rep = restart.resume_after_restart(data_dir=DATA)
    check("C1 boot resumes the left-behind turn by session id",
          rep.get("resumed") is True and rep.get("session_id") == sid
          and rep.get("deferred") == "turnstate", rep)
    check("C2 the left-behind turn still has its durable checkpoint",
          turnstate.live(sid) is True)
    turnstate.drop(sid)

    # --- D: the SIGTERM handler mirrors the same deadline ------------------
    httpapi_src = open(os.path.join(REPO, "src/longrun/core/httpapi.py"),
                       encoding="utf-8").read()
    check("D1 the SIGTERM handler reads the deadline from restart",
          "shutdown_budget_secs" in httpapi_src
          and "restart_deadline_exceeded" in httpapi_src,
          "the SIGTERM path does not mirror the drain deadline")
finally:
    restart._arm_exit = _real_arm
    restart.ledger = _real_ledger
    os.environ.pop("LONGRUN_SHUTDOWN_BUDGET", None)
    for _sid in ("wedged", "me"):
        try:
            inflight.end(_sid)
        except Exception:  # noqa: BLE001
            pass
    shutdown.reset_requested()

print("\n6086e78bd1dd: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
