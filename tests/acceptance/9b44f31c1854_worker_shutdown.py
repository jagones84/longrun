#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the service has ONE idempotent shutdown owner for its background loops.) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""9b44f31c1854 — the service has ONE idempotent shutdown owner for its background loops.

C-002 (quality ledger, 2026-12-01): the routine scheduler, the event pruner and the
per-workspace indexers are daemon threads with no stop/join owner, so a SIGTERM
(`systemctl restart`) relied on the interpreter tearing them down mid-cycle.
`core/shutdown.py` is the owner: workers REGISTER a cooperative stopper at start;
`run_all` calls every stopper ONCE, bounded, and never raises. In-flight agent TURNS
are deliberately out of scope (durable reconcile owns them; killing a turn is banned).

Deterministic: temp data home, no live model, no network.
Run: python3 tests/acceptance/9b44f31c1854_worker_shutdown.py
"""
import os
import sys
import tempfile
import threading
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
TMP = tempfile.mkdtemp(prefix="sf-v1455-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_DATA_HOME"] = TMP
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
os.environ["LONGRUN_ROUTINES_FILE"] = os.path.join(TMP, "routines.json")

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


from longrun.core import shutdown  # noqa: E402
from longrun.core import events  # noqa: E402
from longrun.memory import autoidx  # noqa: E402
from longrun.orchestrate import routines  # noqa: E402

# --- 1. the registry: register / replace / run once / report failures ---------
shutdown.reset()
calls = []
shutdown.register("a", lambda t: calls.append("a"))
shutdown.register("b", lambda t: calls.append("b"))
check("register keeps boot order", shutdown.registered() == ["a", "b"])

rep = shutdown.run_all(timeout=1.0)
check("run_all calls every stopper once, in order", calls == ["a", "b"] and rep["ran"] == ["a", "b"]
      and rep["already"] is False and rep["failed"] == [])

rep2 = shutdown.run_all(timeout=1.0)
check("run_all is idempotent (a second call is a no-op)",
      rep2["already"] is True and calls == ["a", "b"])

shutdown.register("a", lambda t: calls.append("a2"))
check("re-registering a name REPLACES its stopper (no double stop)",
      shutdown.registered() == ["a", "b"])

shutdown.reset()
shutdown.register("boom", lambda t: (_ for _ in ()).throw(RuntimeError("nope")))
shutdown.register("ok", lambda t: calls.append("ok"))
rep3 = shutdown.run_all(timeout=1.0)
check("a raising stopper is REPORTED, the sweep continues",
      rep3["ran"] == ["ok"] and len(rep3["failed"]) == 1 and "boom" in rep3["failed"][0])

shutdown.reset()
check("register ignores an empty name / non-callable", shutdown.registered() == []
      and shutdown.register("", lambda t: None) is None and shutdown.register("x", 1) is None
      and shutdown.registered() == [])

# --- 2. the routine scheduler registers + stops cooperatively ------------------
shutdown.reset()
t = routines.start_scheduler(interval=30)
check("start_scheduler starts the heartbeat thread", t.is_alive())
check("the heartbeat registers its stopper", "routines.scheduler" in shutdown.registered())
t0 = time.monotonic()
stopped = routines.stop_scheduler(timeout=5.0)
elapsed = time.monotonic() - t0
check("stop_scheduler joins the thread, well under the budget",
      stopped is True and not t.is_alive() and elapsed < 4.0, "%.2fs" % elapsed)
check("stop_scheduler is idempotent", routines.stop_scheduler(timeout=5.0) is True)

# --- 3. the event pruner registers + stops ------------------------------------
shutdown.reset()
p = events.start_event_pruning()
check("the pruner starts and registers", p.is_alive() and "events.prune" in shutdown.registered())
p0 = time.monotonic()
pstopped = events.stop_event_pruning(timeout=5.0)
check("stop_event_pruning joins the thread, well under the budget",
      pstopped is True and not p.is_alive() and (time.monotonic() - p0) < 4.0)

# --- 4. the per-workspace indexer registers + stop_all JOINS ------------------
shutdown.reset()
ws = os.path.join(TMP, "ws")
os.makedirs(ws, exist_ok=True)
check("autoidx.start starts a worker and registers its stopper",
      autoidx.start(ws) is True and "autoidx" in shutdown.registered())
i0 = time.monotonic()
iall = autoidx.stop_all(timeout=5.0)
check("stop_all JOINS the indexer, well under the budget",
      iall is True and (time.monotonic() - i0) < 4.0)

# --- 5. run_all drives the real workers end-to-end ----------------------------
shutdown.reset()
rt = routines.start_scheduler(interval=30)
ev = events.start_event_pruning()
au_done = autoidx.start(ws)
check("all three loops registered before shutdown",
      set(shutdown.registered()) == {"routines.scheduler", "events.prune", "autoidx"})
rep4 = shutdown.run_all(timeout=5.0)
check("run_all stops every registered loop",
      rep4["already"] is False and rep4["failed"] == [] and not rt.is_alive() and not ev.is_alive()
      and autoidx.status()["workspaces"] == [])

# --- 6. source locks: the wiring cannot silently regress ----------------------
def _src(rel):
    return open(os.path.join(REPO, "src", "longrun", rel), encoding="utf-8").read()


check("the server's shutdown path runs the owner (httpapi.py finally)",
      "_shutdown.run_all(timeout=5.0)" in _src("core/httpapi.py")
      and "note_stop(\"exit\")" in _src("core/httpapi.py"))
check("the routine scheduler registers + waits on a stop event",
      '_shutdown.register("routines.scheduler", stop_scheduler)' in _src("orchestrate/routines.py")
      and "stop.wait(max(5, int(interval)))" in _src("orchestrate/routines.py"))
check("the pruner registers + waits on a stop event",
      '_shutdown.register("events.prune", stop_event_pruning)' in _src("core/events.py")
      and "stop.wait(PRUNE_INTERVAL_S)" in _src("core/events.py"))
check("the indexer registers and stop_all joins",
      '_shutdown.register("autoidx", stop_all)' in _src("memory/autoidx.py")
      and "t.join(timeout=max(0.1, deadline - time.monotonic()))" in _src("memory/autoidx.py"))
check("in-flight turns are explicitly OUT of the owner's scope (honest limit)",
      "Never kill an agent turn" in _src("core/shutdown.py"))

print("\n%d/%d checks passed" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
