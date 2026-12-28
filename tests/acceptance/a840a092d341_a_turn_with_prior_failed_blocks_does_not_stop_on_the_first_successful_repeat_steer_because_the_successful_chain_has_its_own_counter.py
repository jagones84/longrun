#!/usr/bin/env python3
"""a840a092d341 — prior FAILED blocks must not kill the turn on the first
SUCCESSFUL-repeat steer: the two chains have separate counters.

WHY (measured at source 2026-12-24, agent.py:9696 vs :9728): the failed-call
branch and the successful-repeat branch both incremented the SAME
`_blocked_repeat` (cap `blocked_repeat_cap`, default 2). Two blocked verbatim
re-runs of a failed call left the counter at 2, so the FIRST blocked
successful repeat pushed it to 3 > 2 and the turn stopped
`same_call_repeat` — exactly the recoverable-turn kill the operator forbade
("steer/block only the offending call; the turn continues"). The successful
chain was also never reset on progress, so stale blocks accumulated.

Contract (repeat_success_cap=3, blocked_repeat_cap=2):
  A  2 failed blocks, then a successful call repeated to its cap: the first
     successful steer does NOT stop the turn; the model switches call and the
     turn RECOVERS (`goal_reached`, never `same_call_repeat`)
  B  a pure successful loop still stops `same_call_repeat`, only past its OWN
     blocked cap (cap+1 executions, >=2 successful steers)
  C  the failed chain keeps its own counter: a verbatim failed re-run is
     blocked and steered; past the failed cap the chain is FORGIVEN with a
     warning (2026-12-26: `blocked_repeat` no longer stops the turn — the
     loop is bounded by the iteration budget instead)
  D  source shape: the successful branch increments its OWN per-hash counter
     (`_blocked_by_hash[_call_h]`), the failed branch keeps `_blocked_repeat`

Deterministic: scripted model + stubbed gate, temp data dirs, no network.
Run: python3 tests/acceptance/a840a092d341_a_turn_with_prior_failed_blocks_does_not_stop_on_the_first_successful_repeat_steer_because_the_successful_chain_has_its_own_counter.py
"""
import atexit
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TMP = tempfile.mkdtemp(prefix="lr-a840-")
atexit.register(lambda: shutil.rmtree(TMP, ignore_errors=True))
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "GRAPH_DIR", "EDITS_DIR", "RUNS_DIR",
           "WORKSPACES_ROOT", "THREADS_DIR", "DATA_DIR", "COSTS_DIR"):
    _p = os.path.join(TMP, _k.lower())
    os.environ["LONGRUN_" + _k] = _p
    os.makedirs(_p, exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_OFFLINE"] = "1"
os.environ["LONGRUN_CHAT_TOOL_STEPS"] = "30"
os.environ["LONGRUN_CHAT_TOOL_ITERS"] = "60"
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


def _call(cmd):
    return '{"action":"tool","tool":"shell","args":{"command":"%s"}}' % cmd


FAIL = _call("failme")
SAME = _call("echo same")
DIFF = _call("echo other")


def run_turn(sid, script):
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
        if cmd == "failme":
            obs = "[shell] exit=1 backend=stub sandboxed=False\nstdout: boomfail"
            return {"status": "executed", "observation": obs,
                    "result": {"ok": False, "exit_code": 1, "stdout": "boomfail",
                               "stderr": "boomfail", "backend": "stub"}}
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


def steers(events, needle):
    return [d for k, d in events
            if k == "harness.inject" and "CALL BLOCKED" in (d.get("text") or "")
            and needle in (d.get("text") or "")]


def stop_reason(sid):
    sess = server.load_session(sid) or {}
    return ((sess.get("messages") or [{}])[-1]).get("stop_reason")


# ---- A: 2 failed blocks, then successful repeats, then recovery ------------
# n=0 FAIL executes+ fails; n=1,2 FAIL blocked (failed counter -> 2);
# n=3..6 SAME executes (cap+1=4); n=7 SAME blocked+steered (successful);
# n=8 DIFF executes; n>=9 plain answer.
def script_a(n):
    if n < 3:
        return FAIL
    if n < 8:
        return SAME
    if n == 8:
        return DIFF
    return "Done: read the todos."


evA, exA = run_turn("a840-A", script_a)
check("A1 the failed chain blocked twice before the successful loop",
      len(steers(evA, "it FAILED")) == 2, "failed steers=%d" % len(steers(evA, "it FAILED")))
check("A2 the first successful repeat is STEERED (blocked, not executed)",
      len(steers(evA, "IDENTICAL observation")) >= 1,
      "success steers=%d" % len(steers(evA, "IDENTICAL observation")))
check("A3 the successful call executed cap+1 times, then the guard blocked it",
      len([c for c in exA if c.endswith("echo same")]) == CAP + 1, exA)
check("A4 the turn did NOT stop on the first successful steer: the model switched call",
      any(c.endswith("echo other") for c in exA), exA)
check("A5 the turn RECOVERS to goal_reached, never same_call_repeat",
      stop_reason("a840-A") == "goal_reached", stop_reason("a840-A"))

# ---- B: a pure successful loop still stops past its OWN cap -----------------
evB, exB = run_turn("a840-B", lambda n: SAME)
check("B1 the identical successful call executed cap+1 times before blocking",
      len([c for c in exB if c.endswith("echo same")]) == CAP + 1, exB)
check("B2 it was steered at least blocked_cap times before the stop",
      len(steers(evB, "IDENTICAL observation")) >= BLOCKED_CAP,
      "success steers=%d" % len(steers(evB, "IDENTICAL observation")))
check("B3 the turn does NOT stop same_call_repeat past its own cap (abolished 2026-12-26)",
      stop_reason("a840-B") != "same_call_repeat", stop_reason("a840-B"))

# ---- C: the failed chain is forgiven past the blocked cap ------------------
evC, exC = run_turn("a840-C", lambda n: FAIL)
check("C1 the failed call executed once, then every re-run was refused",
      len([c for c in exC if c.endswith("failme")]) == 1, exC)
check("C2 the failed chain was steered at least blocked_cap times",
      len(steers(evC, "it FAILED")) >= BLOCKED_CAP,
      "failed steers=%d" % len(steers(evC, "it FAILED")))
check("C3 the turn NEVER stops blocked_repeat past the failed cap "
      "(2026-12-26: forgiven; the iteration budget is the bound)",
      stop_reason("a840-C") != "blocked_repeat", stop_reason("a840-C"))

# ---- D: source shape — separate counters, failed branch untouched ----------
with open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"), encoding="utf-8") as f:
    SRC = f.read()
_GATE = "elif _same_obs_n.get(_call_h, 0) >= (1 if tool in _repeat_receipt else _repeat_success_cap):"  # 2026-12-25: receipt lane — idempotent writes enter at one identical re-issue (b58f05b89f3a)
seg = SRC[SRC.index(_GATE):] if _GATE in SRC else ""
seg = seg[:seg.index("work_steps += 1")] if "work_steps += 1" in seg else seg
check("D1 the successful branch has its OWN per-hash counter (separate from the failed chain)",
      "_blocked_by_hash[_call_h] = _blocked_by_hash.get(_call_h, 0) + 1" in seg
      and "_blocked_by_hash[_call_h] > _blocked_repeat_cap" in seg
      and "_blocked_success_repeat" not in SRC)
check("D2 the successful branch no longer increments the failed counter",
      "_blocked_repeat += 1" not in seg)
_fseg = SRC[SRC.index("if _call_h == _last_failed_hash:"):SRC.index(_GATE)] if _GATE in SRC else ""
check("D3 the failed branch keeps its own counter and cap, but past the "
      "cap it breaks the hash (no reset + record + warning) instead of stopping (2026-12-28)",
      "_blocked_repeat += 1" in _fseg
      and "_blocked_repeat > _blocked_repeat_cap" in _fseg
      and "_broken.add(_call_h)" in _fseg
      and "_blocked_repeat = 0" not in _fseg
      and "_repeat_fail_record(" in _fseg
      and '_kg_stop_reason = "blocked_repeat"' not in _fseg)
# 2026-12-27: the no-new-lines reread predicate (5cc3409581e6) sits between
# the counter assignment and the progress clear; the clear itself is unchanged.
check("D4 progress clears the successful chain for THAT call only (no stale accumulation)",
      "_blocked_by_hash.pop(_call_h, None)" in SRC[SRC.index("_same_obs_n[_call_h] ="):][:2000])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
