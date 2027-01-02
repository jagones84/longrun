#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a resumed turn's elapsed time is continuous and never 0.0 with steps.) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""cba50bfb1ecb — a resumed turn's elapsed time is continuous and never 0.0 with steps.

Operator (2026-12-31): an interrupted turn read "WORKED FOR 0.0S · 20 STEPS" — the step
tally counted the whole turn while the clock restarted at 0, because the pre-first-tool
window had NO durable checkpoint: boot resumed that turn as a NEW turn (origin = now)
and the pre-restart segment was dropped from the elapsed time.

Locks:
  A  the streaming worker opens the turn's durable checkpoint at its FIRST instant
     (`turnstate.begin(..., started_ts=_turn_origin)`) — so a restart in the
     pre-first-tool window still has a continuable turn, not a 0-origin orphan;
  B  `turnstate.begin` PRESERVES an existing origin across a re-begin (the worker and
     `agent.chat_once` both open it; the origin must not move forward), while a
     genuinely new turn still stamps now;
  C  `events.turn_begin(started_ts=…)` stores the origin and `turn_end` measures the
     WHOLE turn from it (duration >= the pre-restart segment, never ~0);
  D  the resume path hands the origin to `turn_begin`, and the client clock opens at
     the session's known origin (the render path).

Deterministic: temp data home, no server, no model.
Run: python3 tests/acceptance/cba50bfb1ecb_a_resumed_turn_cumulative_elapsed_time_is_continuous_across_a_restart_and_never_reads_0_0_while_steps_are_counted.py
"""
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-turn-elapsed-")
for _k in ("DATA_DIR", "SESSIONS_DIR", "CONFIG_DIR", "GRAPH_DIR", "RUNS_DIR",
           "EDITS_DIR", "ROLES_DIR", "COSTS_DIR", "THREADS_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import events          # noqa: E402
from longrun.core import turnstate       # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# --- A/B: turnstate.begin preserves the origin across a re-begin -------------
T0 = time.time() - 300.0
turnstate.begin("s-origin", started_ts=T0)
_again = turnstate.begin("s-origin")           # the re-begin (agent.chat_once)
check("A1 turnstate.begin PRESERVES the origin across a re-begin",
      abs(float(turnstate.load("s-origin").get("started_ts")) - T0) < 0.01,
      turnstate.load("s-origin").get("started_ts"))
check("A2 begin() returns the origin actually used (the caller adopts it)",
      abs(float(_again) - T0) < 0.01, _again)
_now = time.time()
turnstate.begin("s-fresh")                      # a genuinely new turn (no existing file)
check("A3 a fresh turn stamps NOW, not a stale origin",
      turnstate.load("s-fresh").get("started_ts") >= _now - 1.0,
      turnstate.load("s-fresh").get("started_ts"))

# --- C: turn_begin stores the origin; turn_end measures the WHOLE turn --------
_done = []
events.add_listener(lambda ev: _done.append(ev)
                    if ev.get("kind") == "chat.done" else None)
_origin = time.time() - 100.0
tok = events.turn_begin("s-dur", started_ts=_origin)
info = events.active_info("s-dur") or {}
check("C1 turn_begin stores the whole-turn origin",
      abs(float(info.get("started_ts") or 0) - _origin) < 0.01, info.get("started_ts"))
events.turn_end("s-dur", tok)
_durs = [ev.get("duration_s") for ev in _done if ev.get("session") == "s-dur"]
check("C2 turn_end measures the WHOLE turn (>= the pre-restart segment, never ~0)",
      bool(_durs) and float(_durs[-1]) >= 95.0,
      "duration_s=%s (a 100 s origin must be honoured)" % _durs)

# --- D: the producer + the render path ---------------------------------------
with open(os.path.join(REPO, "src", "longrun", "core", "httpapi.py"),
          encoding="utf-8") as _f:
    _http = _f.read()
check("D1 the streaming worker opens the checkpoint at the turn's FIRST instant",
      "_turnstate_start.begin(sess[\"id\"], started_ts=_turn_origin)" in _http,
      "the pre-first-tool window must have a continuable turn")
with open(os.path.join(REPO, "src", "longrun", "core", "inflight.py"),
          encoding="utf-8") as _f:
    _inflight = _f.read()
check("D2 the resume path hands the origin to turn_begin",
      "_events.turn_begin(sid, started_ts=(state or {}).get(\"started_ts\"))" in _inflight,
      "a resumed turn re-opens its bracket at the SAME origin")
with open(os.path.join(REPO, "webui", "assets", "app", "04-toolcards.js"),
          encoding="utf-8") as _f:
    _cards = _f.read()
check("D3 the client clock opens at the session's known origin",
      "_turnOrigins[sessionId]" in _cards, "the render must adopt the server origin")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
