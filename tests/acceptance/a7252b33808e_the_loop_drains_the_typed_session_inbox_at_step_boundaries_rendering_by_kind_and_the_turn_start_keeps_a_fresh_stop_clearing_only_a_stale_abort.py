#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the loop drains the TYPED inbox at step boundaries, rendering by) — pins wording/structure/call-shape in agent, core; drift reddens it with the behaviour intact
"""a7252b33808e — the loop drains the TYPED inbox at step boundaries, rendering by
kind; a turn-start clear keeps a FRESH Stop and drops only a STALE abort.

WHY (orchestrator mandate 2026-12-23, W1): W0 built the typed durable inbox but
the loop still drained only untyped steers. W1 makes the loop render each kind —
`user_msg`/`steer_add` a steering user turn, `steer_redirect` REPLACES the
directive, `handoff` an OBSERVATION (never a user bubble), `stop` arms the abort —
and fixes the JAG-431q race: the turn-start clear was UNCONDITIONAL, so a Stop
pressed while the turn was still in the planner window (the UI already showed it
running) was wiped and the whole turn ran anyway ("Stop does nothing").

Contract:
  A  `_drain_inbound` renders by kind: steering user msg / redirect marker /
     handoff observation (NOT a user bubble) / stop -> abort
  B  `clear_stale_abort(sess, since)` KEEPS an abort stamped at/after `since`
     (the live Stop) and clears one from before it (a previous turn)
  C  the loop drains through `_drain_inbound` at BOTH boundaries and no longer
     calls `drain_steer` directly inside the loop

Deterministic: temp data dirs, no network, no model, no server.
Run: python3 tests/acceptance/a7252b33808e_....py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="lr-a7252-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_SESSION_INBOX_DIR"] = os.path.join(TMP, "session_inbox")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.util import session_inbox as IB      # noqa: E402
from longrun.util import steering as ST            # noqa: E402
from longrun.agent import agent as A               # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: %s" % (detail,)) if detail else ""))


# ---- A: render by kind -----------------------------------------------------
SID = "w1-drain"
IB.append(SID, "user_msg", text="hello A")
IB.append(SID, "steer_add", text="append B")
IB.append(SID, "steer_redirect", text="instead do C")
IB.append(SID, "handoff", text="job J7 finished", sender={"type": "job", "id": "J7"})
IB.append(SID, "stop", payload={"reason": "stop"})
msgs, injections, events = [], [], []
A._drain_inbound({"id": SID}, msgs, lambda t, k, **kw: injections.append((k, t)),
                 lambda kind, **d: events.append((kind, d)))
steering = [m for m in msgs if m.get("_steer_ctx")]
check("A1 user_msg + steer_add become steering user turns",
      any("hello A" in m["content"] for m in steering)
      and any("append B" in m["content"] for m in steering))
check("A2 steer_redirect is marked as a REPLACE, not an append",
      any("REPLACE" in m["content"] and "instead do C" in m["content"] for m in steering))
check("A3 handoff is an OBSERVATION, never a user bubble",
      not any("J7 finished" in m.get("content", "") for m in msgs)
      and any("J7 finished" in t for k, t in injections))
check("A4 stop arms the abort with its reason",
      ST.is_aborted(SID) and ST.abort_reason(SID) == "stop")
check("A5 the drain consumed every event (nothing left pending)",
      IB.depth(SID)["pending"] == 0)
ST.clear_abort(SID)

# ---- B: turn-scoped stale-abort clear --------------------------------------
S2 = "w1-abort"
ST.push_abort(S2, "stop")
# a fresh Stop (stamped now) is KEPT by a clear whose `since` is in the past
check("B1 a FRESH Stop survives the turn-start clear",
      ST.clear_stale_abort(S2, 0) is False and ST.is_aborted(S2))
# a stale abort (stamped before `since`) is cleared
ST.clear_abort(S2)
ST.push_abort(S2, "old")
import time as _t   # noqa: E402
check("B2 a STALE abort (before `since`) is cleared",
      ST.clear_stale_abort(S2, _t.time() + 5) is True and not ST.is_aborted(S2))

# ---- C: the loop drains through the one owner ------------------------------
SRC = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
           encoding="utf-8").read()
check("C1 the loop calls `_drain_inbound` at both boundaries",
      SRC.count("_drain_inbound(sess, msgs, _inject, on_event)") >= 2)
check("C2 the loop no longer drains untyped steers inline",
      "for _s in drain_steer(sess[\"id\"]):" not in SRC)
HTTP = open(os.path.join(REPO, "src", "longrun", "core", "httpapi.py"),
            encoding="utf-8").read()
check("C3 both turn-start clears are stale-aware",
      "clear_stale_abort(sess[\"id\"], time.time())" in HTTP)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
