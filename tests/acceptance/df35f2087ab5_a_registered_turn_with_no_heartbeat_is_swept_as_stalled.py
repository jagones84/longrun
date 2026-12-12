#!/usr/bin/env python3
"""A registered turn with no heartbeat is swept as STALLED, not reported running.

Defect (2026-12-12): the "running" marker (`events._ACTIVE_CHAT`) was cleared only
by `turn_end` and its `ts` was never refreshed, so a turn that stopped without
reaching `turn_end` left the session reported "running" forever by the sessions list
and `/api/chat/live`, and `events.turn_active` stayed True so the goal supervisor
(`httpapi._continue_goal_after_turn`) deferred forever: goal active, no turn, no flow.
The marker is now a heartbeat: `publish` refreshes it, and a registration that has
not been refreshed past `limits.turn_stale_secs` is swept, announced and released.
"""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))

from longrun.core import events  # noqa: E402

checks = []


def check(name, ok, extra=""):
    checks.append((name, bool(ok), extra))


BOUND = events._stale_turn_secs()

# --- 1. a FRESH registration is still reported running (no regression) -----------
events.register_active("stale-fresh", {"ev0": 1, "ts": time.time(), "tok": object()})
check("fresh registration is running", events.session_active("stale-fresh") is True)
check("fresh registration is turn_active", events.turn_active("stale-fresh") is True)

# --- 2. a registration past the bound is SWEPT, not "running" -------------------
events.register_active("stale-old", {"ev0": 2, "ts": time.time() - (BOUND + 60), "tok": object()})
check("stale registration is NOT running", events.session_active("stale-old") is False)
check("stale registration is NOT turn_active", events.turn_active("stale-old") is False)
check("stale registration is gone from the snapshot",
      "stale-old" not in events.active_snapshot())
check("stale registration is gone from active_sessions",
      "stale-old" not in events.active_sessions())

# --- 3. the sweep ANNOUNCES itself once, so the UI can clear the row ------------
events.register_active("stale-announced", {"ev0": 3, "ts": time.time() - (BOUND + 60),
                                           "tok": object()})
events.session_active("stale-announced")
rows = events.feed_since(0) if hasattr(events, "feed_since") else []
kinds = [e.get("kind") for e in (rows or [])]
if not rows:
    # fall back to the durable store when the in-memory feed is unavailable
    try:
        with events.db_lock:
            got = events.db().execute(
                "SELECT data FROM events WHERE kind='turn.stalled' ORDER BY id DESC LIMIT 5"
            ).fetchall()
        kinds = ["turn.stalled"] * len(got)
    except Exception:
        pass
check("a turn.stalled notice was published", "turn.stalled" in kinds)

# --- 4. the bound is config-backed ---------------------------------------------
check("stale bound is positive seconds", BOUND >= 60.0, "bound=%s" % BOUND)

failed = [c for c in checks if not c[1]]
for name, ok, extra in checks:
    print(("PASS " if ok else "FAIL ") + name + (("  " + extra) if extra else ""))
print("%d/%d checks passed" % (len(checks) - len(failed), len(checks)))
sys.exit(1 if failed else 0)
