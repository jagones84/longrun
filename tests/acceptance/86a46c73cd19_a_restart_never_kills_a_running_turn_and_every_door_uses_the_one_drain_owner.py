#!/usr/bin/env python3
"""86a46c73cd19 — a restart NEVER kills a running turn, from any door.

Operator (2026-12-14): "a restart killing the running agent shall not occur …
robust and 100% reliable for any type of restart from anywhere." Measured:
the brand menu's `POST /api/home/restart` called `os._exit(3)` in 0.4 s (no
ticket, no drain), and the harness drain itself was bounded (1800 s) — a
turn still live at the bound died mid-step and never resumed (parked, iters 0).

Four doors, one owner:
1. `core/restart._drain_and_exit` exits ONLY when the in-flight set is empty —
   `wait_secs` is a poll slice re-polled until idle; no `forced` exit.
2. `homemove.restart_supervised` (`/api/home/restart`) routes through
   `schedule_restart(force=True)` — ticket first, no raw `os._exit`.
3. The SIGTERM/SIGINT handler waits unbounded in a `wait_idle` loop.
4. The brand-menu copy no longer promises a kill.

Deterministic: source-text pins + a live `_drain_and_exit` run with a fake
in-flight set that empties, proving the exit happens only after idle.

Run: python3 tests/acceptance/86a46c73cd19_a_restart_never_kills_a_running_turn_and_every_door_uses_the_one_drain_owner.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
sys.path.insert(0, REPO)

FAILS = []


def check(label, cond, detail=""):
    if cond:
        print("PASS %s" % label)
    else:
        print("FAIL %s  %s" % (label, str(detail)[:300]))
        FAILS.append(label)


def src(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as fh:
        return fh.read()


import ast


def _exit_calls(path):
    """Real `os._exit(...)` CALLS in a file (AST) — docstring mentions don't count."""
    tree = ast.parse(src(path))
    hits = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and node.func.attr == "_exit":
            hits.append(node.lineno)
    return hits


restart_src = src("src/longrun/core/restart.py")
# 1. Unbounded drain: a re-poll loop until idle; no forced exit anywhere.
check("drain re-polls wait_idle until idle",
      "while True:" in restart_src and "_shutdown.wait_idle(timeout=chunk)" in restart_src,
      "no unbounded re-poll loop")
check("no forced exit (forced=True gone, ledger never forced)",
      "forced=not idle" not in restart_src and "forced=False" in restart_src,
      "a forced exit path still exists")
check("restart_waiting ledger records the wait",
      "harness.restart_waiting" in restart_src)
check("drain is the one owner (only os._exit CALL is inside _arm_exit)",
      len(_exit_calls("src/longrun/core/restart.py")) == 1,
      _exit_calls("src/longrun/core/restart.py"))

homemove_src = src("src/longrun/core/homemove.py")
# 2. The supervised door tickets + drains; no raw exit.
check("home/restart routes through schedule_restart",
      "schedule_restart" in homemove_src and "force=True" in homemove_src)
check("home/restart has no os._exit call (no raw-exit door)",
      _exit_calls("src/longrun/core/homemove.py") == [],
      _exit_calls("src/longrun/core/homemove.py"))

httpapi_src = src("src/longrun/core/httpapi.py")
# 3. SIGTERM waits unbounded (5 s slices), never exits with turns live.
check("SIGTERM handler waits in an unbounded loop",
      "while not _shutdown.wait_idle(timeout=5.0):" in httpapi_src)
check("no bounded 60 s SIGTERM exit",
      "_shutdown.wait_idle(timeout=60.0)" not in httpapi_src)

ui_src = src("webui/assets/app/14-models-approvals.js")
# 4. The brand menu promises drain, not a kill.
check("brand menu copy promises drain, not a kill",
      "never kills a live turn" in ui_src and "will be killed" not in ui_src)

# 5. Behaviour: _drain_and_exit blocks while fake turns are live, exits when empty.
import threading
import time

from longrun.core import restart as R

exited = []
orig_arm = R._arm_exit
R._arm_exit = lambda delay=0.6: exited.append(time.time())

from longrun.core import shutdown as _shutdown

_live = {"x": True}
import longrun.core.inflight as _inflight
_orig_snap = getattr(_inflight, "snapshot", None)


def _fake_snapshot():
    return {"other": {}} if _live["x"] else {}


_inflight.snapshot = _fake_snapshot
t = threading.Thread(target=lambda: R._drain_and_exit("p", "me", 0.05), daemon=True)
t.start()
time.sleep(0.35)
check("drain does NOT exit while a turn is live", not exited, "exited with a live turn")
_live["x"] = False
t.join(timeout=3.0)
check("drain exits once the set is empty", bool(exited))
_inflight.snapshot = _orig_snap
R._arm_exit = orig_arm

print("\n%d checks, %d failed" % (12, len(FAILS)))
sys.exit(1 if FAILS else 0)
