#!/usr/bin/env python3
"""ee2f020cb216 — a zero-fact turn is stopped by the FACT-FREE cap (2026-12-26).

WHY (operator, live case): session 9524401f0c6b re-read the SAME file at
least 5 times while the harness rotated DIFFERENT injection types between
the reads — Observation deliveries, Nudge (CALL BLOCKED), Nudge (REPEAT
WARNING), Nudge (no task list), Closure-check, System (a fresh
continuation turn) — and the Architect circled ~1h around two team.delete
calls it never issued. Every containment measure scored ACTIVITY, not
PROGRESS: the repeat contract forgives repeats (by design, 741a6dd00165),
and the keepgoing `stale` counter reset on ANY executed tool
(`worked = work_steps > 0`), so identical re-reads reset it forever;
harness injections interpolate their counts, so the identical-injection
cap can never fire on them either; the closure-check revives finish
attempts. Measured per type: only a NEW FACT (a call whose observation
differs from that call's previous one — the `_progress_hashes` set)
constitutes progress, and NO injection type adds one.

Contract (runtime `fact_free_rounds`, default 8 — above the longest
legitimate fact-free rhythm the suite locks, 741a6dd00165 §C):
  H  a scripted turn that ONLY re-reads one file (identical args, identical
     bytes) stops `no_progress` — never `same_call_repeat`, never the
     steps budget — and records a durable `turn.no_progress` event.
  I  a turn interleaving the same re-reads with DISTINCT new-fact calls
     completes (the counter resets on facts, not on activity).
  J  a verification rhythm (read, re-read to confirm, answer) completes —
     short fact-free streaks below the cap are untouched.
  K  `no_progress` outranks the closure verifier (`_blocked_stop`) while
     its lifecycle END class is unchanged (the buckets did not move).

Deterministic: scripted model + stubbed gate (pattern of 741a6dd00165),
temp dirs, no network.
Run: python3 tests/acceptance/ee2f020cb216_*.py
"""
import atexit
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="lr-factfree-")
atexit.register(lambda: shutil.rmtree(TMP, ignore_errors=True))
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "GRAPH_DIR", "EDITS_DIR", "RUNS_DIR",
           "WORKSPACES_ROOT", "THREADS_DIR", "DATA_DIR", "COSTS_DIR"):
    _p = os.path.join(TMP, _k.lower())
    os.environ["LONGRUN_" + _k] = _p
    os.makedirs(_p, exist_ok=True)
os.environ["LONGRUN_DATA_HOME"] = os.path.join(TMP, "home")
os.makedirs(os.environ["LONGRUN_DATA_HOME"], exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_OFFLINE"] = "1"
os.environ["LONGRUN_CHAT_TOOL_STEPS"] = "60"
os.environ["LONGRUN_CHAT_TOOL_ITERS"] = "120"
os.environ["LONGRUN_REPEAT_SUCCESS_CAP"] = "3"
os.environ["LONGRUN_BLOCKED_REPEAT_CAP"] = "2"
os.environ["LONGRUN_REPEAT_PROGRESS_WINDOW"] = "3"
os.environ["LONGRUN_REPEAT_PROBE_PROGRESS"] = "3"
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.tools import registry  # noqa: E402

registry._external_tools = lambda: {}
from longrun.core import server  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + (((" :: %s" % (detail,)) if detail else "")))


def _tool(tool, args):
    import json as _j
    return _j.dumps({"action": "tool", "tool": tool, "args": args})


READ = _tool("fs.read", {"path": "/x/rail_tree_fix.py", "max_bytes": 500})
ANSWER = '{"action":"answer","text":"done"}'
CHUNK = "\n".join("line %03d of rail_tree_fix.py" % i for i in range(40))


def prog(i):
    return _tool("shell", {"command": "echo prog-%d" % i})


def run_turn(sid, script):
    state = {"n": 0}

    def fake_stream(msgs, model, role, on_delta, usage=None, cancel=None, **kw):
        text = script(state["n"])
        state["n"] += 1
        on_delta("answer", text)
        return text, "", model

    def fake_gated(tool, args, **kw):
        if tool == "fs.read":
            body = CHUNK[: int((args or {}).get("max_bytes") or 200)]
        elif tool.startswith("shell"):
            body = "out: %s" % ((args or {}).get("command") or "")
        else:
            body = "ok"
        obs = "[%s] exit=0 ok=True backend=stub sandboxed=False\n%s" % (tool, body)
        return {"status": "executed", "observation": obs,
                "result": {"ok": True, "exit_code": 0, "stdout": body,
                           "stderr": "", "backend": "stub"}}

    events = []
    server.stream_with_fallback = fake_stream
    server.api_v02.gated_call = fake_gated
    server.chat_once({"id": sid, "messages": [], "workspace": ""},
                     "verify the rail tree fix file", model="mock",
                     on_delta=lambda c, t: None,
                     on_event=lambda kind, **d: events.append((kind, d)))
    return events, state["n"]


def stop_reason(sid):
    sess = server.load_session(sid) or {}
    return ((sess.get("messages") or [{}])[-1]).get("stop_reason")


def transcript(sid):
    sess = server.load_session(sid) or {}
    return "\n".join(str(m.get("content") or "") for m in (sess.get("messages") or []))


# ---- H: the 9524401f0c6b pattern — identical re-reads forever ---------------
evH, nH = run_turn("factfree-H", lambda n: READ)
check("H1 the zero-fact spin stops no_progress",
      stop_reason("factfree-H") == "no_progress",
      "stop=%s" % stop_reason("factfree-H"))
check("H2 never a repeat stop, never the steps budget",
      stop_reason("factfree-H") not in ("same_call_repeat", "budget"),
      "stop=%s" % stop_reason("factfree-H"))
check("H3 the durable turn.no_progress event fired",
      any(k == "turn.no_progress" for k, _d in evH),
      "events=%s" % [k for k, _d in evH][-6:])
# 2026-12-29 (operator): empty-plan fact-free stops now earn bounded
# recoveries (no_progress_recoveries=3 x fact_free_rounds=8) before the
# honest stop — the spin still ends as no_progress, just after the nudge
# rounds instead of on the first cap. Bound: 8 + 3*8 + slack, far under
# the iters cap (120 in this pin's env).
check("H4 the stop is bounded (fact_free x (1+recoveries), under iters cap)",
      nH <= 40, "model_rounds=%d" % nH)

# ---- I: re-reads interleaved with NEW FACTS complete -------------------------
def script_i(n):
    seq = [READ, READ, prog(1), READ, READ, prog(2), READ, ANSWER]
    return seq[n] if n < len(seq) else ANSWER


evI, _nI = run_turn("factfree-I", script_i)
check("I1 facts reset the counter — the turn COMPLETES",
      "done" in transcript("factfree-I"),
      "stop=%s" % stop_reason("factfree-I"))
check("I2 no no_progress stop on a progressing turn",
      stop_reason("factfree-I") != "no_progress",
      "stop=%s" % stop_reason("factfree-I"))

# ---- J: verification rhythm (read, confirm re-read, answer) ------------------
def script_j(n):
    seq = [READ, READ, READ, ANSWER]
    return seq[n] if n < len(seq) else ANSWER


evJ, _nJ = run_turn("factfree-J", script_j)
check("J1 a short confirmation streak completes untouched",
      "done" in transcript("factfree-J"),
      "stop=%s" % stop_reason("factfree-J"))

# ---- K: no_progress outranks the verifier; lifecycle class unchanged ---------
from longrun.agent import agent as _agent  # noqa: E402
from longrun.memory import lifecycle as _lc  # noqa: E402

check("K1 _blocked_stop('no_progress') is True (no verifier relaunch)",
      _agent._blocked_stop("no_progress") is True)
check("K2 lifecycle still classes no_progress as END_NO_PROGRESS (not blocked)",
      _lc.end_class(None, "no_progress") == _lc.END_NO_PROGRESS
      and _lc.is_blocked_stop("no_progress") is False)

npass = sum(1 for r in RESULTS if r)
print("\n%d/%d checks passed" % (npass, len(RESULTS)))
# 2027-01-01: the turn under test warms the memory embedder in a DAEMON thread
# (`memory.warm_async`). At a normal interpreter shutdown that thread is still
# inside `sentence_transformers` and CPython aborts with
# `terminate called without an active exception` (signal 6) — the 9/9 PASS was
# followed by a CRASH that the battery counted as a red. Leave the process the
# way the other embedder-warming pins do (d093011acec5): exit WITHOUT running
# the daemon teardown.
try:
    shutil.rmtree(TMP, ignore_errors=True)
except Exception:  # noqa: BLE001 — a cleanup must never mask the verdict
    pass
sys.stdout.flush()
sys.stderr.flush()
os._exit(0 if npass == len(RESULTS) else 1)
