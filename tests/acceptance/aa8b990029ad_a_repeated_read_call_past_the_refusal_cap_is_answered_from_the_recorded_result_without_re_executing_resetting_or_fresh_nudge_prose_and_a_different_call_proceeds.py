#!/usr/bin/env python3
"""aa8b990029ad — past the refusal cap a repeat is answered, never forgiven-reset.

WHY (operator 2026-12-28, subjob J24.1): after the mint breaker
(08afa1d7), a session still emitted agent.list/fs.read/job.get dozens of
times. The successful-repeat guard blocked at the cap, but past
`blocked_repeat_cap` it FORGAVE the chain: counter reset to 0, REPEAT
WARNING emitted again every cycle, loop continued until no_progress at
31 rounds. Executions were bounded; rounds and fresh nudge prose were not.

Contract (repeat_success_cap=3, blocked_repeat_cap=2, probe=3):
  A  agent.list emitted 10x verbatim: executes cap+1=4 times, then every
     further identical call is answered from the RECORDED result without
     executing, the counter never resets, REPEAT WARNING appears exactly
     once, and a different call (shell) still executes.
  B  fs.read with a varying window (new hash each round, same path)
     emitted 10x: same contract on the per-path lane — bounded
     executions, one warning, different call executes.

Deterministic: scripted model + stubbed gate, temp dirs, no network.
Run: python3 tests/acceptance/aa8b990029ad_*.py
"""
import atexit
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="lr-aa8b-")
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
os.environ["LONGRUN_CHAT_TOOL_STEPS"] = "80"
os.environ["LONGRUN_CHAT_TOOL_ITERS"] = "160"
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
    print(("PASS " if ok else "FAIL ") + name + ((" :: %s" % detail) if detail else ""))


def _tool(tool, args):
    import json as _j
    return _j.dumps({"action": "tool", "tool": tool, "args": args})


LIST = _tool("agent.list", {})
PROG = _tool("shell", {"command": "echo prog-1"})
ANSWER = '{"action":"answer","text":"done"}'
CHUNK = "\n".join("line %03d of big.py" % i for i in range(40))
LIST_BODY = "8 agent(s) — read one with agent.get"


def prog(i):
    return _tool("shell", {"command": "echo prog-%d" % i})


def run_turn(sid, script):
    state = {"n": 0}
    executed = []
    seen_last = []

    def fake_stream(msgs, model, role, on_delta, usage=None, cancel=None, **kw):
        seen_last.clear()
        seen_last.append(str(msgs))
        text = script(state["n"])
        state["n"] += 1
        on_delta("answer", text)
        return text, "", model

    def fake_gated(tool, args, **kw):
        executed.append(tool)
        if tool == "agent.list":
            body = LIST_BODY
        elif tool == "fs.read":
            mb = int((args or {}).get("max_bytes") or 200)
            body = CHUNK[:mb]
        elif tool == "shell":
            body = "out: prog-1"
        else:
            body = "ok"
        obs = "[%s] exit=0 ok=True backend=stub sandboxed=False\n%s" % (tool, body)
        return {"status": "executed", "observation": obs,
                "result": {"ok": True, "exit_code": 0, "stdout": body,
                           "stderr": "", "backend": "stub"}}

    server.stream_with_fallback = fake_stream
    server.api_v02.gated_call = fake_gated
    server.chat_once({"id": sid, "messages": [], "workspace": ""},
                     "list agents repeatedly then progress", model="mock",
                     on_delta=lambda c, t: None,
                     on_event=lambda kind, **d: None)
    return executed, (seen_last[0] if seen_last else "")


def _count(executed, prefix):
    return sum(1 for t in executed if t.startswith(prefix))


# ---- A: agent.list verbatim, interleaved with distinct progress ----
seq_a = []
for i in range(12):
    seq_a += [LIST, prog(i)]
seq_a.append(ANSWER)
exA, seenA = run_turn("aa8b-A", lambda n: seq_a[n] if n < len(seq_a) else ANSWER)
check("A1 agent.list executes exactly cap+1 times (no probe re-execution after the cap)",
      _count(exA, "agent.list") == CAP + 1,
      "exec=%d" % _count(exA, "agent.list"))
check("A2 REPEAT WARNING emitted exactly once (counter never resets)",
      seenA.count("REPEAT WARNING") == 1,
      "warns=%d" % seenA.count("REPEAT WARNING"))
check("A3 recorded result returned for the refused repeats",
      LIST_BODY in seenA)
check("A4 different calls proceed normally (shell executed)",
      _count(exA, "shell") >= 6, "exec=%d" % _count(exA, "shell"))

# ---- B: fs.read varying window, same path, interleaved with progress ----
def read_i(i):
    return _tool("fs.read", {"path": "/x/big.py", "max_bytes": 200 + i})


seq_b = []
for i in range(12):
    seq_b += [read_i(i), prog(100 + i)]
seq_b.append(ANSWER)
exB, seenB = run_turn("aa8b-B", lambda n: seq_b[n] if n < len(seq_b) else ANSWER)
check("B1 fs.read executes exactly cap+1 times on the per-path lane",
      _count(exB, "fs.read") == CAP + 1,
      "exec=%d" % _count(exB, "fs.read"))
check("B2 REPEAT WARNING emitted exactly once on the per-path lane",
      seenB.count("REPEAT WARNING") == 1,
      "warns=%d" % seenB.count("REPEAT WARNING"))
check("B3 different calls proceed normally (shell executed)",
      _count(exB, "shell") >= 6, "exec=%d" % _count(exB, "shell"))

npass = sum(1 for r in RESULTS if r)
print("\n%d/%d checks passed" % (npass, len(RESULTS)))
sys.exit(0 if npass == len(RESULTS) else 1)
