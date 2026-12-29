#!/usr/bin/env python3
"""d28ea72b2601 — REMAINS-loop root causes (autodebug 20261229-2010/2015).

A) parse_remains must stop at ANY following markdown heading (ATX or bold
   ALL-CAPS), and a bullet whose FIRST sentence/word is an empty word
   ("nothing. <prose>") is empty, not open work.
B) A restart-resumed turn (_continue_turnstate) must reach the SAME remains
   gate as the chat worker — except goal turns, which the goal supervisor owns.
C) sessions.send refuses a placeholder message with the exact cause, before
   any delivery/idempotency bookkeeping.

Run: python3 tests/acceptance/d28ea72b2601_remains_loop_heading_empty_word_resumed_gate_placeholder_send.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.plan import remains_loop  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


# ---- A) parse_remains block terminator + empty-word bullet -----------------
txt = ("**DONE**\n- shipped\n\n**REMAINS**\n- real open item\n\n"
       "## What was weak along the way\n- a weak bullet\n- another weak bullet\n")
check("A1 parse stops at a ## heading after the block",
      remains_loop.parse_remains(txt) == ["real open item"],
      remains_loop.parse_remains(txt))
check("A2 bullet 'nothing. <prose>' yields NO items",
      remains_loop.parse_remains(
          "**REMAINS**\n- nothing. The deliberate non-merge is the instruction.") == [],
      remains_loop.parse_remains(
          "**REMAINS**\n- nothing. The deliberate non-merge is the instruction."))
check("A3 bullet 'nothing — <prose>' yields NO items",
      remains_loop.parse_remains("**REMAINS**\n- nothing — all merged already") == [],
      remains_loop.parse_remains("**REMAINS**\n- nothing — all merged already"))
check("A4 a real bullet still yields its item",
      remains_loop.parse_remains("**REMAINS**\n- wire the UI\n")
      == ["wire the UI"],
      remains_loop.parse_remains("**REMAINS**\n- wire the UI\n"))
check("A5 bare 'nothing' still yields NO items",
      remains_loop.parse_remains("**REMAINS**\nnothing") == [])

# ---- B) resumed turn reaches the remains gate (not for goal turns) ----------
from longrun.core import events, httpapi, inflight  # noqa: E402
from longrun.memory import stores  # noqa: E402
from longrun.agent import agent as _agent  # noqa: E402
from longrun.plan import goal as _goal  # noqa: E402
import threading  # noqa: E402


def _drive_resumed(goal_active):
    sid = "resume-gate-d28e"
    sess = {"id": sid, "model": "m",
            "messages": [{"role": "user", "content": "finish it"}]}
    calls = []
    orig = (events.turn_lock, events.turn_begin, events.turn_end,
            stores.load_session, stores.session_mark, _agent.chat_once,
            httpapi._continue_remains_after_turn, _goal.load)
    events.turn_lock = lambda s: threading.Lock()
    events.turn_begin = lambda s, started_ts=None: "tok"
    events.turn_end = lambda s, tok, publish_done=True: None
    stores.load_session = lambda s: sess
    stores.session_mark = lambda s: 1
    _agent.chat_once = lambda *a, **k: (
        {"content": "**REMAINS**\n- still open"}, "m")
    httpapi._continue_remains_after_turn = (
        lambda s, result=None, failed=False: calls.append((s, result, failed)))
    _goal.load = lambda s: ({"status": "active"} if goal_active else None)
    try:
        inflight._continue_turnstate(sid, {"state": "parked", "iters": 0})
    finally:
        (events.turn_lock, events.turn_begin, events.turn_end,
         stores.load_session, stores.session_mark, _agent.chat_once,
         httpapi._continue_remains_after_turn, _goal.load) = orig
    return calls


calls = _drive_resumed(goal_active=False)
check("B1 resumed non-goal turn calls the remains gate once",
      len(calls) == 1 and calls[0][0].get("id") == "resume-gate-d28e"
      and "still open" in str((calls[0][1] or {}).get("content") or ""), calls)
calls_g = _drive_resumed(goal_active=True)
check("B2 resumed GOAL turn does NOT call the remains gate", calls_g == [], calls_g)

# ---- C) sessions.send refuses a placeholder, delivering nothing -------------
from longrun.tools import tools as _tools  # noqa: E402

delivered = []
_orig = (_tools._session_id, _tools._may_message, _tools._delivery.send)
_tools._session_id = lambda v=None: "peer-1"
_tools._may_message = lambda *a, **k: (True, "")
_tools._delivery.send = lambda *a, **k: delivered.append((a, k)) or {
    "ok": True, "mode": "steer", "message_id": "m1"}
try:
    out = _tools._sessions(
        {"action": "send", "session": "peer-1", "message": "placeholder"},
        "caller-1")
    check("C1 sessions.send 'placeholder' is refused with the cause named",
          out.get("ok") is False
          and ("placeholder" in str(out.get("error") or "").lower()
               or "label" in str(out.get("error") or "").lower()), out)
    check("C2 nothing was delivered for the placeholder", delivered == [], delivered)
    for _msg in ("Proceed", "Continue", "yes", "ok", "stop"):
        _o = _tools._sessions(
            {"action": "send", "session": "peer-1", "message": _msg}, "caller-1")
        check("C3 short legitimate %r is ACCEPTED" % _msg,
              _o.get("ok") is True, _o)
    _n0 = len(delivered)
    for _msg in ("tbd", "dummy"):
        _o = _tools._sessions(
            {"action": "send", "session": "peer-1", "message": _msg}, "caller-1")
        check("C4 bare marker %r is REFUSED" % _msg,
              _o.get("ok") is False, _o)
    check("C5 nothing delivered for bare markers", len(delivered) == _n0, delivered)
finally:
    (_tools._session_id, _tools._may_message, _tools._delivery.send) = _orig

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
