#!/usr/bin/env python3
"""db3e68b0d5e3 — a leaked running mark is bounded by a HARD ceiling, not by foreign events.

WHY: `/api/chat/live` listed `architect` as running with `turn_id: null` while
`/api/tools/running` was empty and `inflight_turns.json` was gone — a PHANTOM. The
2026-12-12 heartbeat refreshed `_ACTIVE_CHAT[sid]["ts"]` on ANY event carrying that
`session`, so a FOREIGN event (a restart notice, another agent's message) kept a
leaked registration alive forever. Fix: `t0` (registration time) bounds it, and only
the turn's OWN events refresh `ts`.

Run: python3 tests/acceptance/db3e68b0d5e3_a_leaked_running_registration_is_swept_by_the_hard_ceiling_even_when_foreign_events_keep_arriving.py
"""
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-a-hard-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "config")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.makedirs(os.environ["LONGRUN_DATA_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import events as E  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


now = time.time()
stale = E._stale_turn_secs()

# A registration whose HEARTBEAT is fresh (100s < stale) but whose registration TIME
# is past the hard ceiling (9 x stale), while FOREIGN events keep arriving.
ts0 = now - 100.0
E.register_active("s-hard", {"ts": ts0, "t0": now - 9 * stale})
for _ in range(3):
    E.publish("chat.user", session="s-hard", text="a foreign notice for this session")

info = E.active_info("s-hard")
check("A1 a FOREIGN event does NOT refresh the heartbeat",
      info is not None and abs(float(info.get("ts")) - ts0) < 1e-6, info)

swept = E._sweep_stale()
item = next((x for x in swept if x.get("session") == "s-hard"), None)
check("A2 an old t0 is swept as `hard` (not `idle`), heartbeat still fresh",
      bool(item) and item.get("why") == "hard", swept)
check("A3 the phantom left the running set", E.session_active("s-hard") is False)

# The turn's OWN events still refresh the heartbeat (liveness must keep working).
now2 = time.time()
E.register_active("s-alive", {"ts": now2 - 100.0, "t0": now2})
E.publish("chat.delta", session="s-alive", text="x")
info2 = E.active_info("s-alive")
check("A4 the turn's OWN event DOES refresh the heartbeat",
      info2 is not None and float(info2.get("ts")) > now2 - 50.0, info2)

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
