#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the shutdown sweep shares ONE budget across stoppers so a single) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""1c5aefb2e4fb — the shutdown sweep shares ONE budget across stoppers so a single
slow loop cannot hold the stop for the whole timeout, while boot order is preserved.

WHY: measured 2026-12-27 — a `systemctl restart` idled 5.00 s while every other
stop was < 1 s. `shutdown.run_all(timeout=...)` handed the WHOLE `timeout` to
EACH stopper, so one registered loop mid-cycle could hold the stop for the full
budget. The budget must bound the SWEEP, not every individual join.

Deterministic: temp data dir, no network, no model, only the shutdown owner.
Run: python3 tests/acceptance/1c5aefb2e4fb_the_shutdown_sweep_shares_one_budget_across_stoppers_so_a_single_slow_loop_cannot_hold_the_stop_for_the_whole_timeout_while_boot_order_is_preserved.py
"""
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
TMP = tempfile.mkdtemp(prefix="sf-shutdown-budget-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_DATA_HOME"] = TMP

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.core import shutdown  # noqa: E402

# --- 1. rapid stoppers: order preserved, budget not consumed ------------------
shutdown.reset()
calls = []
shutdown.register("a", lambda t: calls.append("a"))
shutdown.register("b", lambda t: calls.append("b"))
rep = shutdown.run_all(timeout=1.0)
check("fast sweep keeps boot order", calls == ["a", "b"] and rep["ran"] == ["a", "b"]
      and rep["already"] is False and rep["failed"] == [])

# --- 2. slow stoppers that HONOUR their timeout: the sweep stays bounded ------
# Each stopper sleeps for exactly the timeout it is handed (the real loops do the
# same: `thread.join(timeout=...)`). Before the fix, four stoppers would each get
# the full 2.0 s => ~8 s. With one shared budget the whole sweep must finish near
# 2.0 s, and EVERY hook must still be called, in order.
shutdown.reset()
order = []


def _sleeper(name):
    def _fn(t):
        order.append(name)
        time.sleep(float(t))   # a join that waits its FULL handed budget, as a real loop does
    return _fn


for nm in ("s1", "s2", "s3", "s4"):
    shutdown.register(nm, _sleeper(nm))

t0 = time.monotonic()
rep2 = shutdown.run_all(timeout=2.0)
elapsed = time.monotonic() - t0
check("every stopper is still called once, in boot order",
      rep2["ran"] == ["s1", "s2", "s3", "s4"] and order == ["s1", "s2", "s3", "s4"]
      and rep2["failed"] == [])
check("the sweep is bounded by the ONE budget, not N x budget",
      elapsed < 4.0, "%.2fs" % elapsed)

# --- 3. a hook that RAISES is still reported and the sweep continues ----------
shutdown.reset()
seen = []
shutdown.register("boom", lambda t: (_ for _ in ()).throw(RuntimeError("nope")))
shutdown.register("ok", lambda t: seen.append("ok"))
rep3 = shutdown.run_all(timeout=1.0)
check("a raising stopper is reported, the sweep continues",
      rep3["ran"] == ["ok"] and len(rep3["failed"]) == 1 and "boom" in rep3["failed"][0]
      and seen == ["ok"])

# --- 4. the owner still lives in core/shutdown.py, unchanged in shape ---------
_src = open(os.path.join(REPO, "src", "longrun", "core", "shutdown.py"),
            encoding="utf-8").read()
check("run_all still returns the {already, ran, failed, elapsed} contract",
      '"already": True' in _src and "elapsed = round(" in _src)
check("the budget is shared (one deadline over the hook loop)",
      "deadline = t0 + budget" in _src)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
