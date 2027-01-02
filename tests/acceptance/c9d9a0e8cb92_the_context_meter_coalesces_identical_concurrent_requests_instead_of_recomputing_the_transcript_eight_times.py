#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the context meter coalesces identical concurrent requests.) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""c9d9a0e8cb92 — the context meter coalesces identical concurrent requests.

WHY (stress test, 2026-12-08, operator: "the app is completely overwhelmed ... shall survive
stress tests now is not"). 40 concurrent readers against the live service measured
`/api/context` at **p50 6.2 s, max 8.2 s** while `/api/workspace/tree` stayed under 0.8 s.
The endpoint is a METER the WebUI asks for once per rail row plus the ring, and each call
re-assembled the whole transcript of a 1.8 MB session; with a single-GIL server, eight
IDENTICAL requests did that work eight times, in series.

Contract:
  A eight simultaneous callers with the SAME (session, model) compute ONCE — single-flight,
    not a cache that all eight miss at t=0
  B every caller still gets a complete payload (no caller sees an empty result while the
    winner is still working)
  C a DIFFERENT session/model is measured on its own (no cross-key bleed)
  D the entry expires: a later call recomputes (the number must not freeze)
  E the compaction TRIGGER does not go through this path — `prepare_session_for_turn`
    calls `context_usage` directly, so a meter cache can never delay a compaction
"""
import os
import sys
import tempfile
import threading
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="v-c9d9a0e8cb92-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
for d in ("cfg", "sessions", "graphs", "data"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import httpapi  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


CALLS = []
CALL_LOCK = threading.Lock()


def fake_usage(session_id=None, message=None, model=None, **_kw):
    """A slow stand-in for the real assembly, recording every call."""
    with CALL_LOCK:
        CALLS.append((session_id, model))
    time.sleep(0.25)
    return {"session": session_id, "model": model, "budget_tokens": 1000,
            "tokens_used": 10, "pct": 1.0, "available": True}


httpapi.context_usage = fake_usage
httpapi._CTX_CACHE.clear()
httpapi._CTX_LOCKS.clear()

# ---- A/B. eight simultaneous identical callers -> ONE computation ----------
out = [None] * 8
barrier = threading.Barrier(8)


def worker(i):
    barrier.wait()
    out[i] = httpapi.context_status("sess-A", None)


t0 = time.time()
_ts = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
for t in _ts:
    t.start()
for t in _ts:
    t.join()
elapsed = time.time() - t0

check("A1 eight identical concurrent callers computed ONCE",
      len(CALLS) == 1, CALLS)
check("A2 the eight callers shared ONE measurement instead of 8 x 0.25 s",
      elapsed < 0.8, "%.2fs" % elapsed)
check("B1 every caller got a complete payload",
      all(isinstance(o, dict) and o.get("budget_tokens") == 1000 for o in out), out)

# ---- C. a different key is measured on its own -----------------------------
httpapi.context_status("sess-B", "openrouter:small")
check("C1 a different (session, model) is its own key",
      CALLS[-1] == ("sess-B", "openrouter:small") and len(CALLS) == 2, CALLS)

# ---- D. the entry expires ------------------------------------------------
# The expiry is stamped when the entry is WRITTEN, so shorten the TTL first, cache a fresh
# key under it, then wait past it.
httpapi._CTX_TTL = 0.05
httpapi._CTX_CACHE.clear()
_n0 = len(CALLS)
httpapi.context_status("sess-D", None)
time.sleep(0.12)
httpapi.context_status("sess-D", None)
check("D1 an expired entry is recomputed (the number cannot freeze)",
      len(CALLS) == _n0 + 2 and CALLS[-1] == ("sess-D", None), CALLS)

# ---- E. the compaction trigger bypasses the meter cache -------------------
_src = open(os.path.join(REPO, "src", "longrun", "core", "httpapi.py"),
            encoding="utf-8").read()
_prep = _src[_src.find("def prepare_session_for_turn"):][:2500]
check("E1 the trigger calls context_usage directly, not the cached meter",
      "context_usage(" in _prep and "context_status(" not in _prep, _prep[:400])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
