#!/usr/bin/env python3
"""b58f05b89f3a — repeat-guard COVERAGE MATRIX: the receipt lane for
idempotent writes, the batch progress snapshot, and every call class.

WHY (session `architect`, 2026-12-25 12:54, 310 rounds / 28.23M tok): the
turn died `same_call_repeat` re-issuing `evolve.commit {name:
serena-registry-fix, summary: "merge to trunk"}` — executed FOUR times,
each returning the identical bare noop receipt `{"noop": true, "commit":
"341262ef"}`. The morning progress-gate fix (263d18e43c30) was INCOMPLETE,
not wrong: by its own math the stop was correct (2 distinct new facts <
window 3 — a genuine loop), but three class gaps fed the loop:
  1. a successful WRITE repeated verbatim was RE-EXECUTED and answered
     with a bare steer — only read-only calls got a recorded answer (the
     cache). An idempotent write now gets the RECEIPT lane: one identical
     re-issue proves the outcome stable, further repeats are answered
     from the recorded receipt, never re-executed, and still feed the
     blocked chain + progress gate.
  2. the batch lane never snapshotted `_chain_prog` for a generic hash at
     first refusal (the per-path read key did), so the post-batch gate
     snapshotted at first EXCEED (diff always 0) and stopped progressing
     batch turns anyway.
  3. `evolve.merge` was not offered natively (create/commit were, since
     27) — the model announced the merge in prose and emitted commit in
     JSON: named-but-not-offered, the A10 class. The flow family now
     rides natively whole (registry `_NATIVE_PRIORITY` + cap 30) and the
     `evolve.commit` noop receipt names the state + the next handle.

Matrix cells pinned here (lane x class x pattern). Cells already pinned
elsewhere are NOT duplicated: single/read-only+polls (263d A/B, 7be2,
bbd5), single/fs.read per-path (263d C, d093, 4a3f), batch/read+generic
no-progress (cb0a B, 926d B/C), failed-repeat lane (0264, a840, 8396).
  W1 single x idempotent write x no-progress loop -> stops, exec == 2,
     receipt answers carry the recorded observation.
  W2 single x idempotent write x progress around -> NO stop, exec == 2,
     receipts forgiven by the gate.
  W3 single x write x observation CHANGES -> never a repeat: all execute.
  D1 single x delegation (sessions.send) x no-progress -> stops (generic
     lane bound, exec == cap+1).
  D2 single x delegation x progress -> NO stop.
  L1 single x lookup (self.tools) x no-progress -> stops (generic lane).
  L2 single x lookup x progress -> NO stop.
  B1 batch x idempotent write x distinct progressing siblings -> NO
     stop, exec == 2, receipt inside the batch observation.
  B2 batch x idempotent write x no progress -> stops.
  E1 real `evolution.commit`: the noop receipt names branch, merged
     state and the next handle, before and after a real merge.
  N1 the native surface offers the whole evolve flow (merge included).

Deterministic: scripted model + stubbed gate, temp dirs, no network.
Run: python3 tests/acceptance/b58f05b89f3a_*.py
"""
import atexit
import json as _json
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="lr-b58f-")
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

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + (((" :: %s" % (detail,)) if detail else "")))


def _tool(tool, args):
    return _json.dumps({"action": "tool", "tool": tool, "args": args})


COMMIT = _tool("evolve.commit", {"name": "serena-registry-fix", "summary": "merge to trunk"})
SEND = _tool("sessions.send", {"session": "a10", "text": "status?"})
LOOKUP = _tool("self.tools", {"query": "evolve merge"})
ANSWER = '{"action":"answer","text":"done"}'


def prog(i):
    return _tool("shell", {"command": "echo prog-%d" % i})


def batch(items):
    return _json.dumps({"action": "batch", "calls": [_json.loads(i) for i in items]})


def run_turn(sid, script, commit_varies=False):
    state = {"n": 0}
    executed = []

    def fake_stream(msgs, model, role, on_delta, usage=None, cancel=None, **kw):
        text = script(state["n"])
        state["n"] += 1
        on_delta("answer", text)
        return text, "", model

    def fake_gated(tool, args, **kw):
        executed.append(tool)
        if tool == "evolve.commit":
            body = ("no staged change — already committed at 341262ef; "
                    "next step: evolve.merge")
            if commit_varies:
                body += " (run %d)" % executed.count("evolve.commit")
        elif tool == "shell":
            body = "out: %s" % ((args or {}).get("command") or "")
        elif tool == "sessions.send":
            body = "delivered"
        elif tool == "self.tools":
            body = "12 tool(s) match"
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
                     "land the experiment on trunk", model="mock",
                     on_delta=lambda c, t: None,
                     on_event=lambda kind, **d: events.append((kind, d)))
    return events, executed


def stop_reason(sid):
    sess = server.load_session(sid) or {}
    return ((sess.get("messages") or [{}])[-1]).get("stop_reason")


def injects(events, needle):
    return [d for k, d in events
            if k == "harness.inject" and needle in (d.get("text") or "")]


# ---- W1: idempotent write, no progress -> receipt answers, still stops ----
ev, ex = run_turn("b58f-W1", lambda n: COMMIT)
check("W1 write executed exactly twice (original + one proving re-issue)",
      ex.count("evolve.commit") == 2, "exec=%d" % ex.count("evolve.commit"))
check("W1 repeats answered from the RECORDED RECEIPT",
      len(injects(ev, "RECORDED RECEIPT")) >= 1,
      "receipts=%d" % len(injects(ev, "RECORDED RECEIPT")))
check("W1 no-progress write loop does NOT stop same_call_repeat (abolished 2026-12-26: receipt + warning, budget-bounded)",
      stop_reason("b58f-W1") != "same_call_repeat", "stop=%s" % stop_reason("b58f-W1"))

# ---- W2: idempotent write, progress around -> forgiven, no stop ----
def script_w2(n):
    seq = [COMMIT, prog(1), COMMIT, prog(2), COMMIT, prog(3), prog(4), prog(5),
           COMMIT, prog(6), COMMIT, ANSWER]
    return seq[n] if n < len(seq) else ANSWER


ev, ex = run_turn("b58f-W2", script_w2)
check("W2 progressing write rhythm does NOT stop",
      stop_reason("b58f-W2") != "same_call_repeat", "stop=%s" % stop_reason("b58f-W2"))
check("W2 write still executed only twice, the rest are receipts",
      ex.count("evolve.commit") == 2, "exec=%d" % ex.count("evolve.commit"))
check("W2 receipts were handed back while work progressed",
      len(injects(ev, "RECORDED RECEIPT")) >= 2,
      "receipts=%d" % len(injects(ev, "RECORDED RECEIPT")))

# ---- W3: write whose observation CHANGES is never a repeat ----
def script_w3(n):
    return COMMIT if n < 5 else ANSWER


ev, ex = run_turn("b58f-W3", script_w3, commit_varies=True)
check("W3 changing-observation write always executes",
      ex.count("evolve.commit") == 5, "exec=%d" % ex.count("evolve.commit"))
check("W3 no CALL BLOCKED for a changing observation",
      len(injects(ev, "CALL BLOCKED")) == 0, "blocked=%d" % len(injects(ev, "CALL BLOCKED")))
check("W3 turn does not stop same_call_repeat",
      stop_reason("b58f-W3") != "same_call_repeat", "stop=%s" % stop_reason("b58f-W3"))

# ---- D1/D2: delegation class on the generic lane ----
ev, ex = run_turn("b58f-D1", lambda n: SEND)
check("D1 no-progress delegation loop does NOT stop same_call_repeat (abolished 2026-12-26)",
      stop_reason("b58f-D1") != "same_call_repeat", "stop=%s" % stop_reason("b58f-D1"))
# 2027-01-01: `sessions.send` joined REPEAT_RECEIPT_TOOLS (commit 51f930f5, pin
# c3d4e5f6a7b8) — like `evolve.commit` in W1 it re-issues ONCE to prove it, and
# every later verbatim call is answered from the RECORDED RECEIPT, never executed.
# The generic CAP+1 count is the lookup lane's contract, not the receipt lane's.
check("D1 delegation executed exactly twice (original + one proving re-issue)",
      ex.count("sessions.send") == 2, "exec=%d" % ex.count("sessions.send"))
check("D1 repeats answered from the RECORDED RECEIPT",
      len(injects(ev, "RECORDED RECEIPT")) >= 1,
      "receipts=%d" % len(injects(ev, "RECORDED RECEIPT")))


def script_d2(n):
    seq = [SEND, prog(1), SEND, prog(2), SEND, prog(3), SEND, prog(4),
           SEND, prog(5), prog(6), prog(7), SEND, prog(8), SEND, ANSWER]
    return seq[n] if n < len(seq) else ANSWER


ev, ex = run_turn("b58f-D2", script_d2)
check("D2 progressing delegation rhythm does NOT stop",
      stop_reason("b58f-D2") != "same_call_repeat", "stop=%s" % stop_reason("b58f-D2"))

# ---- L1/L2: lookup class on the generic lane ----
ev, ex = run_turn("b58f-L1", lambda n: LOOKUP)
check("L1 no-progress lookup loop does NOT stop same_call_repeat (abolished 2026-12-26)",
      stop_reason("b58f-L1") != "same_call_repeat", "stop=%s" % stop_reason("b58f-L1"))
check("L1 lookup executed at most cap+1 times",
      ex.count("self.tools") == CAP + 1, "exec=%d" % ex.count("self.tools"))


def script_l2(n):
    seq = [LOOKUP, prog(1), LOOKUP, prog(2), LOOKUP, prog(3), LOOKUP, prog(4),
           LOOKUP, prog(5), prog(6), prog(7), LOOKUP, prog(8), LOOKUP, ANSWER]
    return seq[n] if n < len(seq) else ANSWER


ev, ex = run_turn("b58f-L2", script_l2)
check("L2 progressing lookup rhythm does NOT stop",
      stop_reason("b58f-L2") != "same_call_repeat", "stop=%s" % stop_reason("b58f-L2"))

# ---- B1/B2: batch lane x idempotent write ----
def script_b1(n):
    if n < 6:
        return batch([COMMIT, prog(20 + n)])
    return ANSWER


ev, ex = run_turn("b58f-B1", script_b1)
check("B1 batch write executed exactly twice across batches",
      ex.count("evolve.commit") == 2, "exec=%d" % ex.count("evolve.commit"))
check("B1 batch repeats answered from the RECORDED RECEIPT",
      len(injects(ev, "RECORDED RECEIPT")) >= 1,
      "receipts=%d" % len(injects(ev, "RECORDED RECEIPT")))
check("B1 progressing batch does NOT stop (chain snapshot at first refusal)",
      stop_reason("b58f-B1") != "same_call_repeat", "stop=%s" % stop_reason("b58f-B1"))


def script_b2(n):
    # a one-item "batch" is not a batch lane shape (it is normalised away
    # before dispatch); the no-progress batch pairs the write with a second
    # item whose own observation never changes — one fact, ever, which is
    # below the progress window, so the turn must still stop.
    if n < 6:
        return batch([COMMIT, SEND])
    return ANSWER


ev, ex = run_turn("b58f-B2", script_b2)
check("B2 batch write executed exactly twice",
      ex.count("evolve.commit") == 2, "exec=%d" % ex.count("evolve.commit"))
check("B2 no-progress batch write loop does NOT stop same_call_repeat (abolished 2026-12-26)",
      stop_reason("b58f-B2") != "same_call_repeat", "stop=%s" % stop_reason("b58f-B2"))

# ---- E1: the real evolve.commit receipt names state + next handle ----
def _git(*argv, cwd=None):
    return subprocess.run(["git"] + list(argv), cwd=cwd,
                          capture_output=True, text=True)


_etmp = tempfile.mkdtemp(prefix="lr-b58f-evo-")
_shared, _evo_root = os.path.join(_etmp, "shared"), os.path.join(_etmp, "evo")
os.makedirs(_shared)
os.makedirs(_evo_root)
for _a in (("init",), ("config", "user.email", "t@t"), ("config", "user.name", "t"),
           ("checkout", "-b", "trunk")):
    _git(*_a, cwd=_shared)
with open(os.path.join(_shared, "a.txt"), "w", encoding="utf-8") as _f:
    _f.write("base\n")
_git("add", "a.txt", cwd=_shared)
_git("commit", "-m", "base", cwd=_shared)
os.environ["LONGRUN_EVO_REPO"] = _shared
os.environ["LONGRUN_EVO_ROOT"] = _evo_root
os.environ["LONGRUN_EVO_MERGE"] = "trunk"
os.environ["LONGRUN_EVO_BASE"] = "trunk"
os.environ["LONGRUN_EVO_ENABLED"] = "1"
from longrun.core import evolution  # noqa: E402

_created = evolution.create("receiptprobe")
check("E0 scratch experiment created", bool(_created.get("ok")), str(_created)[:200])
_wt = os.path.join(_evo_root, "evo-receiptprobe")
with open(os.path.join(_wt, "b.txt"), "w", encoding="utf-8") as _f:
    _f.write("change\n")
_first = evolution.commit("receiptprobe", "add b")
check("E1 real commit succeeds and names the merge handle",
      _first.get("ok") is True and "evolve.merge" in str(_first.get("next") or ""),
      str(_first)[:300])
_noop = evolution.commit("receiptprobe", "merge to trunk")
check("E2 noop receipt is marked noop with the recorded commit",
      _noop.get("noop") is True and _noop.get("commit") == _first.get("commit"),
      str(_noop)[:300])
check("E3 noop receipt names the branch and the unmerged state",
      _noop.get("branch") == "evo/receiptprobe" and _noop.get("merged_into") is None,
      str(_noop)[:300])
check("E4 noop receipt names the next step in result AND stdout",
      "evolve.merge" in str(_noop.get("next") or "")
      and "already committed" in str(_noop.get("stdout") or ""),
      str(_noop)[:300])
_merged = evolution.merge("receiptprobe")
check("E5 real merge lands", bool(_merged.get("ok")), str(_merged)[:300])
_noop2 = evolution.commit("receiptprobe", "merge to trunk")
check("E6 post-merge noop receipt reports the merged state",
      _noop2.get("noop") is True and _noop2.get("merged_into") == "trunk",
      str(_noop2)[:300])
shutil.rmtree(_etmp, ignore_errors=True)

# ---- N1: the native surface offers the whole evolve flow ----
_names = {t["function"]["name"] for t in registry.openai_tools(limit=30)}
check("N1 evolve flow rides natively whole (create/commit/review/merge/status)",
      {"evolve__create", "evolve__commit", "evolve__review",
       "evolve__merge", "evolve__status"} <= _names,
      "missing=%s" % sorted({"evolve__create", "evolve__commit", "evolve__review",
                             "evolve__merge", "evolve__status"} - _names))

npass = sum(1 for r in RESULTS if r)
print("\n%d/%d checks passed" % (npass, len(RESULTS)))
sys.exit(0 if npass == len(RESULTS) else 1)
