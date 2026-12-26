#!/usr/bin/env python3
"""741a6dd00165 — a SUCCESSFUL repeat can never kill a turn (2026-12-26).

WHY (operator order, THIRD recurrence of the `same_call_repeat` turn stop):
2026-12-25 10:45 and 12:54 (session `architect`), then 2026-12-26 07:59
(session `telegram`, 55.2s, 24 rounds, 1.19M tok): an inventory turn died
re-reading `docs/ARCHITECTURE.md` (windows 8000 -> 2000 -> 500 -> 500 ->
500, byte-identical head) between `agent.list` polls and `todo.update`s.
The two 2026-12-25 fixes (progress window 77fccf1a; receipt lane +
batch snapshot 318d9a66) each narrowed the stop but kept it: the gate
scored progress as DISTINCT new-observation hashes since the chain
began, and verification work — re-reads, re-polls, re-checks — returns
identical bytes BY DESIGN (the correct outcome of a check is the same
bytes), so it scored ~0 new facts and the turn died mid-inventory.

The operator's redesign (this pin's contract): a successful repeat is
answered from the recorded result (cache for reads, receipt for
idempotent writes), past the blocked cap the chain is FORGIVEN with a
VISIBLE `REPEAT WARNING` and a durable `repeat.answered` event, and NO
code path may stop a turn `same_call_repeat` again. Runaway cost is
bounded by the content-blind budgets only: `chat_tool_steps` (256),
`chat_tool_iters` (4200), keepgoing rounds, wall clock. FAILED repeats
keep their stops (`failed_repeat` / `blocked_repeat`, untouched family).

Contract (repeat_success_cap=3, blocked_repeat_cap=2):
  A  the Telegram pattern (status prose + todo.write/update + agent.list
     polls + re-reads of one file, almost no new hashes) COMPLETES.
  B  the agent.list polling rhythm COMPLETES.
  C  the evolve.commit identical write COMPLETES via the recorded receipt
     (executed exactly twice: original + one proving re-issue).
  D  an endless loop (stuck call interleaved with distinct progressing
     calls) is answered from cache, shows the REPEAT WARNING, records
     `repeat.answered`, and is bounded by the NAMED budget: the turn
     stops `budget` (chat_tool_steps), never `same_call_repeat`; the
     stuck call's executions stay at cap+1 (closing rounds included).
  E  a FAILED repeat still stops `failed_repeat` past its cap.

Deterministic: scripted model + stubbed gate, temp dirs, no network.
Run: python3 tests/acceptance/741a6dd00165_*.py
"""
import atexit
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="lr-nostop-")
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
os.environ["LONGRUN_REPEAT_PROGRESS_WINDOW"] = "3"
os.environ["LONGRUN_REPEAT_PROBE_PROGRESS"] = "3"
CAP = 3
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.tools import registry  # noqa: E402

registry._external_tools = lambda: {}
from longrun.core import server  # noqa: E402
from longrun.core import events as EV  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + (((" :: %s" % (detail,)) if detail else "")))


def _tool(tool, args):
    import json as _j
    return _j.dumps({"action": "tool", "tool": tool, "args": args})


LIST = _tool("agent.list", {})
COMMIT = _tool("evolve.commit", {"name": "receipt-x", "summary": "merge to trunk"})
TODO_WRITE = _tool("todo.write", {"todos": [{"label": "inventory", "deps": [], "parent": None},
                                            {"label": "classify", "deps": [], "parent": None}]})
TODO_UPD = _tool("todo.update", {"steps": [{"id": "n1", "status": "done",
                                            "evidence": "inventory taken", "sources": ["git"]}]})
ANSWER = '{"action":"answer","text":"done"}'
CHUNK = "\n".join("line %03d of ARCHITECTURE.md" % i for i in range(40))


def read(mb):
    return _tool("fs.read", {"path": "/x/ARCHITECTURE.md", "max_bytes": mb})


def prog(i):
    return _tool("shell", {"command": "echo prog-%d" % i})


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
        executed.append(tool + ":" + cmd if tool.startswith("shell") else tool)
        if tool == "agent.list":
            body = "8 agent(s) — read one with agent.get"
        elif tool == "fs.read":
            body = CHUNK[: int((args or {}).get("max_bytes") or 200)]
        elif tool == "evolve.commit":
            body = '{"noop": true, "commit": "abc1234", "next": "evolve.merge"}'
        elif tool.startswith("shell"):
            if cmd.startswith("echo boom"):
                return {"status": "error",
                        "observation": "[shell] exit=1 ok=False\nkaboom: same failure",
                        "result": {"ok": False, "exit_code": 1, "stdout": "",
                                   "stderr": "kaboom: same failure", "backend": "stub"}}
            body = "out: %s" % cmd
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
                     "inventory the stranded branches", model="mock",
                     on_delta=lambda c, t: None,
                     on_event=lambda kind, **d: events.append((kind, d)))
    return events, executed


def stop_reason(sid):
    sess = server.load_session(sid) or {}
    return ((sess.get("messages") or [{}])[-1]).get("stop_reason")


def transcript(sid):
    sess = server.load_session(sid) or {}
    return "\n".join(str(m.get("content") or "") for m in (sess.get("messages") or []))


# ---- A: the Telegram pattern completes --------------------------------------
def script_a(n):
    seq = [TODO_WRITE,
           "Inventory proven — closing n1 and classifying the stranded branches.",
           read(8000), LIST, read(2000), read(500), read(500), read(500),
           read(500), TODO_UPD,
           "Inventory closed — now classifying the stranded branches.",
           read(500), LIST, ANSWER]
    return seq[n] if n < len(seq) else ANSWER


evA, exA = run_turn("nostop-A", script_a)
check("A1 Telegram pattern does NOT stop same_call_repeat",
      stop_reason("nostop-A") != "same_call_repeat", "stop=%s" % stop_reason("nostop-A"))
check("A2 Telegram pattern COMPLETES (the answer lands)",
      "done" in transcript("nostop-A"))
check("A3 re-read executions bounded (per-path cache, no free re-runs)",
      exA.count("fs.read") <= CAP + 2, "reads=%d" % exA.count("fs.read"))

# ---- B: agent.list polling rhythm completes ---------------------------------
def script_b(n):
    seq = [LIST, prog(1), LIST, prog(2), LIST, prog(3), LIST, prog(4),
           LIST, prog(5), LIST, prog(6), prog(7), LIST, ANSWER]
    return seq[n] if n < len(seq) else ANSWER


evB, exB = run_turn("nostop-B", script_b)
check("B1 polling rhythm does NOT stop same_call_repeat",
      stop_reason("nostop-B") != "same_call_repeat", "stop=%s" % stop_reason("nostop-B"))
check("B2 polling rhythm COMPLETES (the answer lands)",
      "done" in transcript("nostop-B"))

# ---- C: evolve.commit identical write completes via receipt ------------------
evC, exC = run_turn("nostop-C", lambda n: COMMIT if n < 8 else ANSWER)
check("C1 identical write does NOT stop same_call_repeat",
      stop_reason("nostop-C") != "same_call_repeat", "stop=%s" % stop_reason("nostop-C"))
check("C2 write executed exactly twice (original + one proving re-issue)",
      exC.count("evolve.commit") == 2, "exec=%d" % exC.count("evolve.commit"))
check("C3 repeats answered from the RECORDED RECEIPT",
      "RECORDED RECEIPT" in transcript("nostop-C"))
check("C4 the turn COMPLETES (the answer lands)", "done" in transcript("nostop-C"))

# ---- D: endless loop -> cache + warning + event, bounded by the budget ------
STUCK = _tool("shell", {"command": "echo same"})


def script_d(n):
    # 2 progressing calls per stuck call: the steps budget (60) is reached
    # well inside the iteration cap (120), so the NAMED budget is the one
    # that fires — deterministically, not by a race between the two caps.
    return STUCK if n % 3 == 0 else prog(n)


evD, exD = run_turn("nostop-D", script_d)
_stuck_exec = sum(1 for e in exD if e.endswith(":echo same"))
check("D1 endless loop does NOT stop same_call_repeat",
      stop_reason("nostop-D") != "same_call_repeat", "stop=%s" % stop_reason("nostop-D"))
check("D2 the NAMED budget fires (stop_reason == budget: chat_tool_steps)",
      stop_reason("nostop-D") == "budget", "stop=%s" % stop_reason("nostop-D"))
check("D3 stuck executions stay at cap+1 (closing rounds honour the refusal)",
      _stuck_exec == CAP + 1, "stuck_exec=%d" % _stuck_exec)
check("D4 the REPEAT WARNING is visible in the turn",
      "REPEAT WARNING" in transcript("nostop-D"))
try:
    _ev = EV.query_events(session="nostop-D", kind="repeat.answered", limit=50)
except Exception:  # noqa: BLE001
    _ev = []
check("D5 a durable repeat.answered event is recorded", len(_ev) >= 1,
      "events=%d" % len(_ev))

# ---- E: a FAILED repeat still stops failed_repeat ----------------------------
def script_e(n):
    return _tool("shell", {"command": "echo boom-%d" % n})


evE, exE = run_turn("nostop-E", script_e)
check("E1 failed repeat still stops failed_repeat (family untouched)",
      stop_reason("nostop-E") == "failed_repeat", "stop=%s" % stop_reason("nostop-E"))

npass = sum(1 for r in RESULTS if r)
print("\n%d/%d checks passed" % (npass, len(RESULTS)))
sys.exit(0 if npass == len(RESULTS) else 1)
