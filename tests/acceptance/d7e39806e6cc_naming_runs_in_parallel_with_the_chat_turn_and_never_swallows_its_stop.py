#!/usr/bin/env python3
"""d7e39806e6cc — naming runs IN PARALLEL with the chat turn and never swallows its Stop

WHY: measured live on `architect` (2026-12-08). The 🏷 (`nameThreads`) job was
started at 16:23:06 (`threads.naming`) while that session had a chat turn running
since 16:20:50. `autoname_async` took `events.turn_lock(sid)` BEFORE calling the
subroutine, so the run sat in the queue for the WHOLE turn: the turn ended at
16:32:35, the first `threads.updated` (a real title) was written at 16:33:07 —
while `/api/sessions` already reported `naming: true` and the rail painted the
control as busy. The operator: *"voglio giri in parallelo"*.

So this pins:
  A) the naming job starts and finishes WHILE a chat turn holds the session's turn
     lock (it no longer queues behind it);
  B) a Stop it consumes is cleared only when the run OWNS the session — a live
     chat's Stop belongs to the chat (the JAG-461 rule the compactor already runs),
     otherwise the operator's Stop would do nothing.

Deterministic: temp dirs, no model, no network, no live server.
"""
import atexit
import os
import shutil
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

tmp = tempfile.mkdtemp(prefix="sf-naming-par-")
atexit.register(lambda: shutil.rmtree(tmp, ignore_errors=True))
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(tmp, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(tmp, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(tmp, "events.db")
os.environ["LONGRUN_THREADS_DIR"] = os.path.join(tmp, "threads")
os.environ["LONGRUN_GRAPH_DIR"] = tmp
os.environ["LONGRUN_RUNS_DIR"] = os.path.join(tmp, "runs")
os.environ["LONGRUN_WORKSPACES_ROOT"] = os.path.join(tmp, "ws")
for d in ("cfg", "sessions", "threads", "runs", "ws"):
    os.makedirs(os.path.join(tmp, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server            # noqa: E402 — breaks the import cycle
from longrun.core import httpapi as H      # noqa: E402
from longrun.core import events            # noqa: E402
from longrun.util import steering          # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def wait_for(fn, timeout=4.0):
    """Poll `fn` until true — the runs happen on their own daemon threads."""
    end = time.time() + timeout
    while time.time() < end:
        try:
            if fn():
                return True
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.01)
    return False


published = []
H.publish = lambda kind, **kw: published.append(dict(kind=kind, **kw))
H._record_llm_cost = lambda *a, **k: None


def fake_name(sess, model=None, cancel=None):
    return {"ok": True, "session": (sess or {}).get("id"), "titled": 0,
            "remaining": 0, "model": "fake"}


H.autoname_untitled = fake_name

# ---- A: the run does NOT wait for the chat turn's lock --------------------
sid_a = "par-a"
turn = events.turn_lock(sid_a)
turn.acquire()                       # a live chat turn holds it for its whole turn
try:
    t0 = time.time()
    r = H.autoname_async({"id": sid_a, "messages": []})
    named = wait_for(lambda: any(p.get("kind") == "threads.named" and p.get("session") == sid_a
                                 for p in published), timeout=3.0)
    dt = time.time() - t0
    check("A1 the run STARTS while a chat turn holds the turn lock",
          r.get("started") is True, r)
    check("A2 it FINISHES without waiting for the lock (<= 2s)", named and dt < 2.0,
          {"named": named, "secs": round(dt, 3)})
    check("A3 the in-flight guard is released",
          # 2026-12-31: the discard lives in the naming thread's `finally`, AFTER the
          # `threads.named` publish A2 waits on — a bare synchronous read raced with
          # it (measured: 5/5 on the base, ~3/5 once the abort path gained a little
          # work). Poll instead: the intent (the guard IS released) is unchanged.
          wait_for(lambda: sid_a not in H._NAMING_IN_FLIGHT),
          set(H._NAMING_IN_FLIGHT))
finally:
    turn.release()

# ---- B1: a Stop is consumed when the run OWNS the session ----------------
sid_b = "par-b"
steering.push_abort(sid_b)
H.autoname_async({"id": sid_b, "messages": []})
check("B1 no chat turn: the Stop it consumed is cleared",
      wait_for(lambda: steering.is_aborted(sid_b) is False))

# ---- B2: a live chat's Stop is NOT swallowed -----------------------------
sid_c = "par-c"
events.register_active(sid_c, {"ev0": 0, "ts": time.time()})
steering.push_abort(sid_c)
H.autoname_async({"id": sid_c, "messages": []})
done = wait_for(lambda: sid_c not in H._NAMING_IN_FLIGHT)
check("B2 a chat turn is live: the naming run still ends", done)
check("B3 the chat's Stop SURVIVES the naming run",
      steering.is_aborted(sid_c) is True)
events.forget_session_runtime(sid_c)
steering.clear_abort(sid_c)

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
