#!/usr/bin/env python3
"""a8bda675a037 — a repeated MINTING call never executes twice.

WHY (operator 2026-12-28, "fix the root causes of error generations"):
a session re-emitted `job.create` ~12x when `job.delete`/`job.wait` was
intended, minting placeholder jobs until the open-job cap stopped it as a
side effect. The successful-repeat guard never fired: it keys on an
IDENTICAL observation (`_same_obs_n`), but every mint returns a FRESH id
(created job J100, J101, ...), so the observation always differs, the
count resets to 0, and every verbatim re-issue EXECUTES and mints again.
The failed twin (`_last_failed_hash`) is one slot cleared by ANY
interleaved success, so fail -> progress -> same-fail executes again too.

Contract (mechanism, not prose — no prompt rule is added):
  A  a verbatim successful `job.create` re-issued in the same turn is NOT
     executed a second time: exactly ONE execution, the recorded receipt
     (naming the first job) is returned with CALL BLOCKED, and a
     DIFFERENT next call (`job.get`) proceeds normally.
  B  a verbatim FAILED `job.create` re-issued after an interleaved
     success is still NOT executed again: exactly ONE execution, the
     recorded exact failure is returned, and the turn continues.

Deterministic: scripted model + stubbed gate, temp dirs, no network.
Run: python3 tests/acceptance/a8bda675a037_*.py
"""
import atexit
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="lr-a8bd-")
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


CREATE = _tool("job.create", {"aim": "do the real work item", "agents": ["A9"]})
GET = _tool("job.get", {"job": "J100"})
PROG = _tool("shell", {"command": "echo prog-1"})
ANSWER = '{"action":"answer","text":"done"}'
FAIL_ERR = "job.create refused: aim is not a unit of work (test)"


def run_turn(sid, script, fail_create=False):
    state = {"n": 0, "mint": 0}
    executed = []
    seen_msgs = []

    def fake_stream(msgs, model, role, on_delta, usage=None, cancel=None, **kw):
        seen_msgs.append(str(msgs))
        text = script(state["n"])
        state["n"] += 1
        on_delta("answer", text)
        return text, "", model

    def fake_gated(tool, args, **kw):
        executed.append(tool)
        if tool == "job.create":
            state["mint"] += 1
            if fail_create:
                body = FAIL_ERR
                obs = "[job.create] exit=1 ok=False backend=stub\n%s" % body
                return {"status": "executed", "observation": obs,
                        "result": {"ok": False, "code": "refused",
                                   "retryable": False, "error": body,
                                   "exit_code": 1, "stdout": "", "stderr": body,
                                   "backend": "stub"}}
            jid = "J%d" % (99 + state["mint"])
            body = "created job %s [created]" % jid
            obs = "[job.create] exit=0 ok=True backend=stub\n%s" % body
            return {"status": "executed", "observation": obs,
                    "result": {"ok": True, "exit_code": 0, "stdout": body,
                               "stderr": "", "backend": "stub",
                               "data": {"job": {"id": jid}}}}
        if tool == "job.get":
            body = "job J100 created"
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
                     "create the job then check it", model="mock",
                     on_delta=lambda c, t: None,
                     on_event=lambda kind, **d: None)
    return executed, "\n".join(seen_msgs)


# ---- A: verbatim successful mint re-issued — no second side effect ----
seq_a = [CREATE, CREATE, CREATE, GET, ANSWER]
exA, seenA = run_turn("a8bd-A", lambda n: seq_a[n] if n < len(seq_a) else ANSWER)
check("A1 repeated successful job.create executed EXACTLY once",
      exA.count("job.create") == 1, "exec=%d" % exA.count("job.create"))
check("A2 recorded receipt returned (CALL BLOCKED naming first job J100)",
      "CALL BLOCKED" in seenA and "J100" in seenA)
check("A3 no second job minted (J101 never appears)",
      "J101" not in seenA)
check("A4 a different next call proceeds (job.get executed)",
      sum(1 for t in exA if t.startswith("job.get")) == 1,
      "exec=%d" % sum(1 for t in exA if t.startswith("job.get")))

# ---- B: verbatim FAILED mint after an interleaved success — no re-execution ----
seq_b = [CREATE, PROG, CREATE, CREATE, ANSWER]
exB, seenB = run_turn("a8bd-B", lambda n: seq_b[n] if n < len(seq_b) else ANSWER,
                      fail_create=True)
check("B1 repeated failed job.create executed EXACTLY once despite interleaved success",
      exB.count("job.create") == 1, "exec=%d" % exB.count("job.create"))
check("B2 recorded exact failure returned on the refused repeat",
      "CALL BLOCKED" in seenB and FAIL_ERR in seenB)
check("B3 interleaved progressing call still executed",
      sum(1 for t in exB if t.startswith("shell")) == 1,
      "exec=%d" % sum(1 for t in exB if t.startswith("shell")))

npass = sum(1 for r in RESULTS if r)
print("\n%d/%d checks passed" % (npass, len(RESULTS)))
sys.exit(0 if npass == len(RESULTS) else 1)
