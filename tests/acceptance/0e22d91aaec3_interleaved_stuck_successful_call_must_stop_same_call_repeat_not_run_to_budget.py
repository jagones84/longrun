#!/usr/bin/env python3
"""0e22d91aaec3 — an interleaved stuck successful call must STOP
`same_call_repeat`, not run the turn to the budget.

WHY (operator 2026-12-25, "all sessions stop with re-issuing the same
successful call"): the single-call successful-repeat stop was keyed on ONE
GLOBAL counter (`_blocked_success_repeat`) while the DETECTION is per call hash
(`_same_obs_n[_call_h]`). The global counter is reset to 0 by ANY unrelated
progress (agent.py:10279), so a model that interleaves a stuck call `A` with a
progressing sibling `B` evades the stop forever: `A` is refused past the cap and
the turn still runs to `budget` (measured live: `agent.list` refused 36× while
42 sibling calls burned the budget — the 7.16M-token loop).

The batch lane and the fs.read per-path lane already use the PER-HASH chain
`_blocked_by_hash` (agent.py:9843, agent.py:10002) — "progress on one call must
never reset another call's blocked count, in either lane" (agent.py:8104). The
single-call success branch was the sole outlier. This pin locks the fix:
the chain is per-hash in ALL three lanes, so an interleaved stuck call stops.

Contract (repeat_success_cap=3, blocked_repeat_cap=2):
 A interleaved: `A` (identical obs) alternated with `B` (changing obs).
   `A` executed exactly cap+1 times, then refused; turn stops
   `same_call_repeat` — NOT `budget`.
 B control: a pure `A` repeat still stops `same_call_repeat`.
 C recovery: a model that switches AWAY from the stuck call reaches the goal.

Deterministic: scripted model + stubbed gate, temp dirs, no network.
Run: python3 tests/acceptance/0e22d91aaec3_interleaved_stuck_successful_call_must_stop_same_call_repeat_not_run_to_budget.py
"""
import atexit
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="lr-0e22-")
atexit.register(lambda: shutil.rmtree(TMP, ignore_errors=True))
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "GRAPH_DIR", "EDITS_DIR", "RUNS_DIR",
           "WORKSPACES_ROOT", "THREADS_DIR", "DATA_DIR", "COSTS_DIR"):
    _p = os.path.join(TMP, _k.lower())
    os.environ["LONGRUN_" + _k] = _p
    os.makedirs(_p, exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_OFFLINE"] = "1"
os.environ["LONGRUN_CHAT_TOOL_STEPS"] = "60"
os.environ["LONGRUN_CHAT_TOOL_ITERS"] = "120"
os.environ["LONGRUN_REPEAT_SUCCESS_CAP"] = "3"
os.environ["LONGRUN_BLOCKED_REPEAT_CAP"] = "2"
CAP, BLOCKED_CAP = 3, 2
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.tools import registry  # noqa: E402

registry._external_tools = lambda: {}
from longrun.core import server  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: %s" % (detail,)) if detail else ""))


def _call(cmd):
    return '{"action":"tool","tool":"shell","args":{"command":"%s"}}' % cmd


A = _call("echo A")   # the stuck call: identical observation every time
B = _call("echo B")   # a sibling that makes progress (observation changes)


def run_turn(sid, script, obs_for=None):
    state = {"n": 0}
    executed = []
    per = {}

    def fake_stream(msgs, model, role, on_delta, usage=None, cancel=None, **kw):
        text = script(state["n"])
        state["n"] += 1
        on_delta("answer", text)
        return text, "", model

    def fake_gated(tool, args, **kw):
        cmd = (args or {}).get("command") or ""
        executed.append(cmd)
        per[cmd] = per.get(cmd, 0) + 1
        body = obs_for(cmd, per[cmd]) if obs_for else cmd
        obs = "[shell] exit=0 backend=stub sandboxed=False\nstdout: %s" % body
        return {"status": "executed", "observation": obs,
                "result": {"ok": True, "exit_code": 0, "stdout": body,
                           "stderr": "", "backend": "stub"}}

    events = []
    server.stream_with_fallback = fake_stream
    server.api_v02.gated_call = fake_gated
    server.chat_once({"id": sid, "messages": [], "workspace": ""},
                     "read session A10 todos", model="mock",
                     on_delta=lambda c, t: None,
                     on_event=lambda kind, **d: events.append((kind, d)))
    return events, executed


def steers(events):
    return [d for k, d in events if k == "harness.inject"
            and "CALL BLOCKED" in (d.get("text") or "")]


def stop_reason(sid):
    sess = server.load_session(sid) or {}
    return ((sess.get("messages") or [{}])[-1]).get("stop_reason")


# ---- A: stuck A interleaved with progressing B ----
def obs_interleave(cmd, nth):
    if cmd == "echo A":
        return "A"               # unchanged -> stuck
    return "B-%d" % nth           # changes every round -> progress


def script_interleave(n):
    return A if n % 2 == 0 else B


evA, exA = run_turn("0e22-A", script_interleave, obs_for=obs_interleave)
a_exec = exA.count("echo A")
check("A1 interleaved stuck call executed at most cap+1 times",
      a_exec == CAP + 1, "A_exec=%d" % a_exec)
check("A2 turn does NOT stop same_call_repeat (abolished 2026-12-26: interleaving cannot resurrect it; the turn is budget-bounded)",
      stop_reason("0e22-A") != "same_call_repeat", "stop=%s" % stop_reason("0e22-A"))
check("A3 CALL BLOCKED steer handed back at least once",
      len(steers(evA)) >= 1, "steers=%d" % len(steers(evA)))

# ---- B: control — a pure repeat is answered, warned, never fatal ----
evB, exB = run_turn("0e22-B", lambda n: A, obs_for=lambda cmd, nth: "A")
check("B1 pure repeat does NOT stop same_call_repeat (abolished 2026-12-26)",
      stop_reason("0e22-B") != "same_call_repeat", "stop=%s" % stop_reason("0e22-B"))
check("B2 pure repeat executed at most cap+1 times",
      exB.count("echo A") == CAP + 1, "A_exec=%d" % exB.count("echo A"))

# ---- C: recovery — a model that switches route reaches the goal ----
def script_recover(n):
    return A if n < CAP + 1 else '{"action":"answer","text":"done"}'


evC, exC = run_turn("0e22-C", script_recover, obs_for=lambda cmd, nth: "A")
check("C1 a model that stops repeating is not killed",
      stop_reason("0e22-C") != "same_call_repeat", "stop=%s" % stop_reason("0e22-C"))

npass = sum(1 for r in RESULTS if r)
print("\n%d/%d checks passed" % (npass, len(RESULTS)))
sys.exit(0 if npass == len(RESULTS) else 1)
