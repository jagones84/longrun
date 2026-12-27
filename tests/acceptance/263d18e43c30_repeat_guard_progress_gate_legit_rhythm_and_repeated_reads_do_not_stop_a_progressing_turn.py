#!/usr/bin/env python3
"""263d18e43c30 — the successful-repeat guard judges PROGRESS, not counts.

WHY (operator 2026-12-25, "gli agenti continuano a stopparsi per repeated
tool call"): the `same_call_repeat` stop judged ONE call in isolation — same
call + identical masked observation past the caps -> turn dead — while the
turn around it was producing new facts. Measured live: `agent.list` refused
8x across saved coordinator sessions 2026-12-22..25 (6x in `architect`
alone), and the 2026-12-25 10:45 Architect turn stopped at round 12
mid-delegation. A status/list/read call is also self-defeating to refuse
forever: the state it reads changes OUTSIDE the turn, and the refusal froze
the model's only window onto it.

The class fix (agent.py, 2026-12-25 progress gate): the stop now requires a
NO-PROGRESS turn — fewer than `repeat_progress_window` DISTINCT calls with
a new/changed observation since the repeated chain began (a hash enters the
fact set once, so one re-polled sibling can never fake progress and the
interleaved-evasion pins 0e22/d093 keep their stop). A refused read-only
call is answered with the CACHED observation and earns one probe
re-execution per `repeat_probe_progress` new facts.

Contract (repeat_success_cap=3, blocked_repeat_cap=2, window=probe=3):
  A  a TRUE loop (one effectful call, identical observation, zero other
     facts) NEVER stops `same_call_repeat` (2026-12-26, operator order —
     third recurrence): past the cap it is answered from the recorded
     result, forgiven with a visible REPEAT WARNING + `repeat.answered`
     event, and bounded only by the step/iteration budgets; executions
     stay at cap+1 (the closing rounds honour the refusal too).
  B  a coordinator rhythm — `agent.list` (identical observation) re-issued
     between DISTINCT progressing calls — never stops; the turn answers;
     list executions stay bounded (cap + at most one probe per window).
  C  repeated identical fs.read chunks (and a varying-window re-read whose
     lines mostly overlap) interleaved with distinct progressing work are
     answered from cache / forgiven — no `same_call_repeat`, turn answers.

Deterministic: scripted model + stubbed gate, temp dirs, no network.
Run: python3 tests/acceptance/263d18e43c30_*.py
"""
import atexit
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="lr-263d-")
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
CAP = 3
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


LIST = _tool("agent.list", {})
READ = _tool("fs.read", {"path": "/x/big.py", "max_bytes": 200})
ANSWER = '{"action":"answer","text":"done"}'

CHUNK = "\n".join("line %03d of big.py" % i for i in range(40))


def run_turn(sid, script):
    state = {"n": 0}
    executed = []

    def fake_stream(msgs, model, role, on_delta, usage=None, cancel=None, **kw):
        text = script(state["n"])
        state["n"] += 1
        on_delta("answer", text)
        return text, "", model

    def fake_gated(tool, args, **kw):
        executed.append(tool)
        if tool == "agent.list":
            body = "8 agent(s) — read one with agent.get"
        elif tool == "fs.read":
            mb = int((args or {}).get("max_bytes") or 200)
            body = CHUNK[:mb]
        elif tool == "shell":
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
                     "coordinate the team and read the file", model="mock",
                     on_delta=lambda c, t: None,
                     on_event=lambda kind, **d: events.append((kind, d)))
    return events, executed


def stop_reason(sid):
    sess = server.load_session(sid) or {}
    return ((sess.get("messages") or [{}])[-1]).get("stop_reason")


def prog(i):
    return _tool("shell", {"command": "echo prog-%d" % i})


# ---- A: a true no-progress loop still stops ----
A_CALL = _tool("shell", {"command": "echo same"})
evA, exA = run_turn("263d-A", lambda n: A_CALL)
check("A1 true loop does NOT stop same_call_repeat (abolished 2026-12-26)",
      stop_reason("263d-A") != "same_call_repeat", "stop=%s" % stop_reason("263d-A"))
check("A2 true loop executed at most cap+1 times",
      sum(1 for t in exA if t.startswith("shell")) == CAP + 1,
      "exec=%d" % sum(1 for t in exA if t.startswith("shell")))

# ---- B: coordinator rhythm — agent.list between distinct progressing calls ----
def script_b(n):
    seq = [LIST, prog(1), LIST, prog(2), LIST, prog(3), LIST, prog(4),
           LIST, prog(5), LIST, prog(6), prog(7), LIST, prog(8), LIST, ANSWER]
    return seq[n] if n < len(seq) else ANSWER

evB, exB = run_turn("263d-B", script_b)
check("B1 progressing rhythm does NOT stop same_call_repeat",
      stop_reason("263d-B") != "same_call_repeat", "stop=%s" % stop_reason("263d-B"))
check("B2 agent.list executions bounded (cap + probes, no free re-runs)",
      CAP + 1 <= exB.count("agent.list") <= CAP + 3,
      "exec=%d" % exB.count("agent.list"))
check("B3 the turn still answers", sum(1 for t in exB if t.startswith("shell")) >= 6,
      "prog exec=%d" % sum(1 for t in exB if t.startswith("shell")))

# ---- C: repeated reads during progressing work ----
def script_c(n):
    seq = [READ, prog(11), READ, prog(12), READ, prog(13), READ, prog(14),
           READ, prog(15), prog(16), READ,
           _tool("fs.read", {"path": "/x/big.py", "max_bytes": 2000}),
           prog(17), ANSWER]
    return seq[n] if n < len(seq) else ANSWER

evC, exC = run_turn("263d-C", script_c)
check("C1 repeated reads during work do NOT stop same_call_repeat",
      stop_reason("263d-C") != "same_call_repeat", "stop=%s" % stop_reason("263d-C"))
check("C2 fs.read executions bounded (cap + probes per path)",
      exC.count("fs.read") <= CAP + 3, "exec=%d" % exC.count("fs.read"))

npass = sum(1 for r in RESULTS if r)
print("\n%d/%d checks passed" % (npass, len(RESULTS)))
sys.exit(0 if npass == len(RESULTS) else 1)
