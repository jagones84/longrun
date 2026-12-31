#!/usr/bin/env python3
"""b37ecbf39d16 — steer-aware subagent wait: steer_pending early return, child stays collectable.

WHY (autodebug 20261229-1830, measured live 2026-12-29): an operator steer queued
at 18:25:08 was applied only at 18:25:57 — the parent turn was blocked inside
`subagent.collect()`'s single `entry["done"].wait(timeout=SUBAGENT_WAIT)` (144000 s),
so the loop boundary that drains steers was unreachable for 93 s. The fix: collect
waits in slices and, when the PARENT session has a pending steer, returns
{"ok": False, "steer_pending": True, ...} WITHOUT popping `_running` — the child
keeps running and stays collectable; the chat caller renders it as a non-failing
observation (act on the steer now, re-collect later), never a failed delegation.
With no steer, the wait/timeout behaviour is unchanged.

Run: python3 tests/acceptance/b37ecbf39d16_steer_aware_subagent_wait_returns_steer_pending_and_keeps_child_collectable.py
"""
import atexit
import os
import shutil
import sys
import tempfile
import threading
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TMP = tempfile.mkdtemp(prefix="lr-b37e-")
atexit.register(lambda: shutil.rmtree(TMP, ignore_errors=True))
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "GRAPH_DIR", "EDITS_DIR", "RUNS_DIR",
           "WORKSPACES_ROOT", "THREADS_DIR", "DATA_DIR", "COSTS_DIR"):
    _p = os.path.join(TMP, _k.lower())
    os.environ["LONGRUN_" + _k] = _p
    os.makedirs(_p, exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_OFFLINE"] = "1"
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import subagent as SUB          # noqa: E402
from longrun.util import steering                 # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


PARENT = "parent-sess-b37e"
SID = "sub_b37ecbf39d16"
entry = {
    "id": SID, "state": None, "goal": "fake child that never finishes on its own",
    "result": None, "done": threading.Event(), "parent_run_id": PARENT,
    "session": PARENT, "output_schema": None, "acceptance_criteria": [],
}
with SUB._lock:
    SUB._running[SID] = entry

try:
    # ---- (d) no steer: timeout path unchanged -----------------------------
    t0 = time.time()
    res = SUB.collect(SID, timeout=0.6, parent_session_id=PARENT)
    el = time.time() - t0
    check("D1 no-steer collect times out as before",
          res.get("ok") is False and res.get("error") == "subagent timeout"
          and not res.get("steer_pending") and el >= 0.5, res)
    check("D2 timeout leaves the entry in _running (unchanged)",
          SUB._running.get(SID) is entry)

    # ---- (a)+(b) steer arrives mid-wait: early structured return ----------
    def _push_later():
        time.sleep(0.3)
        steering.push_steer(PARENT, "stop that, do this instead")
    threading.Thread(target=_push_later, daemon=True).start()
    box = {}

    def _collect():
        try:
            box["res"] = SUB.collect(SID, timeout=30, parent_session_id=PARENT)
        except Exception as e:  # noqa: BLE001
            box["err"] = e

    th = threading.Thread(target=_collect, daemon=True)
    t0 = time.time()
    th.start()
    th.join(5)
    el = time.time() - t0
    res = box.get("res") or {}
    check("A1 collect returns within ~2s of the steer (no 30s block)",
          not th.is_alive() and el < 2.0,
          "elapsed=%.2f alive=%s err=%s" % (el, th.is_alive(), box.get("err")))
    check("A2 result is steer_pending with the subagent id",
          res.get("steer_pending") is True and res.get("ok") is False
          and res.get("subagent_id") == SID
          and "steer" in str(res.get("error") or ""), res)
    check("A3 _running still holds the entry (child stays collectable)",
          SUB._running.get(SID) is entry and not entry["done"].is_set())

    # ---- (c) child finishes later: a re-collect returns its verdict -------
    entry["result"] = {"ok": True, "status": "done", "summary": "fake child finished",
                       "trace": [], "error": ""}
    entry["done"].set()
    res2 = SUB.collect(SID, timeout=5, parent_session_id=PARENT)
    check("C1 re-collect after completion returns the child verdict",
          res2.get("ok") is True and res2.get("summary") == "fake child finished", res2)
    check("C2 completed entry is popped (existing semantics)",
          SID not in SUB._running)
finally:
    steering.forget_steers(PARENT)
    with SUB._lock:
        SUB._running.pop(SID, None)

# ---- caller wiring (source pins) -------------------------------------------
_agent = open(os.path.join(REPO, "src/longrun/agent/agent.py"), encoding="utf-8").read()
check("E1 chat caller passes parent_session_id=sess id to collect",
      'parent_session_id=sess["id"]' in _agent)
check("E2 chat caller renders steer_pending as a non-failing observation",
      "steer_pending" in _agent and "still running" in _agent)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
