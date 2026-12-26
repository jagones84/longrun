#!/usr/bin/env python3
"""bbd56a895e0d — a LIVE scripted turn re-issuing an identical SUCCESSFUL call is
BLOCKED and STEERED (the turn keeps working), not killed at the cap; the steer
recovers the goal.

WHY (measured 2026-12-23, session `architect`, "the A10 peek loop"): the model
re-issued the SAME `sessions.list {query:"A10"}` four times, each returning a
byte-identical observation, and the `same_call_repeat` cap KILLED the whole turn
(8 steps, 1,081,920 tok, the todos never read). The static pin `7be210ec6338`
pins the SOURCE SHAPE; THIS pin proves the BEHAVIOUR on the REAL loop — drive
`server.chat_once` with a scripted model + a stubbed tool gate and assert the turn
SURVIVES a repeating successful call.

Contract (repeat_success_cap=3, blocked_repeat_cap=2):
  A  the identical successful call is executed `cap + 1` times, then BLOCKED —
     the turn emits a `CALL BLOCKED` steer instead of re-executing it
  B  the turn CONTINUES (the steer rounds run) and stops `same_call_repeat` only
     past the blocked cap — never at the first cap crossing
  C  a model that SWITCHES call after the steer RECOVERS: the turn closes
     `goal_reached`, not `same_call_repeat`

Measured RED before the fix (same script, pre-fix source): 5 executions, 0 steers,
`same_call_repeat` in BOTH scenarios — the turn died at the cap crossing and the
recovery model never got its chance. GREEN after: 4 executions, ≥1 steer, A stops
only past the ceiling, B recovers.

Deterministic: scripted model + stubbed gate, temp data dirs, no network, no
router, no server.
Run: python3 tests/acceptance/bbd56a895e0d_a_live_scripted_turn_re_issuing_an_identical_successful_call_is_blocked_and_steered_keeping_the_turn_alive_until_the_blocked_cap_and_the_steer_recovers_the_goal.py
"""
import atexit
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TMP = tempfile.mkdtemp(prefix="lr-bbd56-")
atexit.register(lambda: shutil.rmtree(TMP, ignore_errors=True))
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "GRAPH_DIR", "EDITS_DIR", "RUNS_DIR",
           "WORKSPACES_ROOT", "THREADS_DIR", "DATA_DIR", "COSTS_DIR"):
    _p = os.path.join(TMP, _k.lower())
    os.environ["LONGRUN_" + _k] = _p
    os.makedirs(_p, exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_OFFLINE"] = "1"
os.environ["LONGRUN_CHAT_TOOL_STEPS"] = "20"
os.environ["LONGRUN_CHAT_TOOL_ITERS"] = "40"
os.environ["LONGRUN_REPEAT_SUCCESS_CAP"] = "3"
os.environ["LONGRUN_BLOCKED_REPEAT_CAP"] = "2"
CAP, BLOCKED_CAP = 3, 2
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry  # noqa: E402
registry._external_tools = lambda: {}

from longrun.core import server          # noqa: E402 — breaks the import cycle
from longrun.agent import agent as A     # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: %s" % (detail,)) if detail else ""))


SAME = '{"action":"tool","tool":"shell","args":{"command":"echo same"}}'
DIFF = '{"action":"tool","tool":"shell","args":{"command":"echo other"}}'


def run_turn(sid, script):
    """Drive ONE real turn with a scripted model + a stubbed gate.

    Returns (events, executed) where `executed` is the list of shell commands the
    gate was actually asked to run — the exact signal the repeat guard governs.
    """
    state = {"n": 0}
    executed = []

    def fake_stream(msgs, model, role, on_delta, usage=None, cancel=None, **kw):
        text = script(state["n"])
        state["n"] += 1
        on_delta("answer", text)
        return text, "", model

    def fake_gated(tool, args, **kw):
        cmd = (args or {}).get("command") or ""
        executed.append("%s:%s" % (tool, cmd))
        obs = "[shell] exit=0 backend=stub sandboxed=False\nstdout: %s" % (cmd or "x")
        return {"status": "executed", "observation": obs,
                "result": {"ok": True, "exit_code": 0, "stdout": cmd, "stderr": "",
                           "backend": "stub"}}

    events = []
    server.stream_with_fallback = fake_stream
    server.api_v02.gated_call = fake_gated
    server.chat_once({"id": sid, "messages": [], "workspace": ""},
                     "read session A10 todos", model="mock",
                     on_delta=lambda c, t: None,
                     on_event=lambda kind, **d: events.append((kind, d)))
    return events, executed


def steers(events):
    return [d for k, d in events
            if k == "harness.inject" and "CALL BLOCKED" in (d.get("text") or "")]


def stop_reason(sid):
    sess = server.load_session(sid) or {}
    return ((sess.get("messages") or [{}])[-1]).get("stop_reason")


def iterations(sid):
    sess = server.load_session(sid) or {}
    return ((sess.get("messages") or [{}])[-1]).get("iterations") or 0


# ---- A: the model re-issues the SAME successful call forever ----------------
evA, exA = run_turn("bbd56-A", lambda n: SAME)
same_A = [c for c in exA if c.endswith("echo same")]
check("A1 the identical call is executed cap+1 times, then the guard stops re-running it",
      len(same_A) == CAP + 1, "executed=%d cap+1=%d" % (len(same_A), CAP + 1))
check("A2 the harness BLOCKS it and hands back a CALL BLOCKED steer",
      len(steers(evA)) >= 1, "steers=%d" % len(steers(evA)))
check("A3 the turn does NOT stop `same_call_repeat` past the blocked cap (abolished 2026-12-26: forgiven + warned, budget-bounded)",
      stop_reason("bbd56-A") != "same_call_repeat")
check("A4 the turn genuinely CONTINUED past the cap crossing (steer rounds ran)",
      iterations("bbd56-A") > len(same_A),
      "iterations=%d executed=%d" % (iterations("bbd56-A"), len(same_A)))

# ---- C: the model SWITCHES call after the steer -> RECOVERS ------------------
def script_switch(n):
    return SAME if n < 5 else (DIFF if n == 5 else "Done: read the todos.")


evB, exB = run_turn("bbd56-B", script_switch)
check("C1 the steer fired on the repeated call",
      len(steers(evB)) >= 1, "steers=%d" % len(steers(evB)))
check("C2 the model then ran a DIFFERENT call (the steer was actionable)",
      any(c.endswith("echo other") for c in exB), exB)
check("C3 the turn RECOVERS: it closes `goal_reached`, never `same_call_repeat`",
      stop_reason("bbd56-B") == "goal_reached", stop_reason("bbd56-B"))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
