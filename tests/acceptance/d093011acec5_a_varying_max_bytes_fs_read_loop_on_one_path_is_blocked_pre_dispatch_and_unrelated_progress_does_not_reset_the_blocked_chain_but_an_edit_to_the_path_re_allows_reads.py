#!/usr/bin/env python3
"""d093011acec5 — a varying-max_bytes fs.read loop on ONE path is blocked
pre-dispatch; unrelated progress does not reset its blocked chain; an edit to
the path re-allows reads.

WHY (measured 2026-12-25, Architect turn 09:11, 19 rounds / 1.04M tok,
same_call_repeat on fs.read): the pre-dispatch successful-repeat branch keys
on the exact call hash, so varying max_bytes (200->500->2000) changes the
hash every round and evades it; the per-path twin keys on the exact normalized
observation, so a growing prefix changes the observation and its counter
resets to 0; and _blocked_success_repeat resets on ANY non-same-obs
progress, so interleaved different calls erase the chain. Net: identical-
content reads executed many times, then the whole turn stopped instead of
steering only the offending call.

Contract (repeat_success_cap=3, blocked_repeat_cap=2):
  A  varying-max_bytes reads of one path whose returned lines mostly repeat
     already-seen lines are BLOCKED pre-dispatch after cap repeats (4
     executions), steered, and stop same_call_repeat only past the blocked cap
  B  unrelated successful progress between blocked attempts does NOT reset the
     per-path blocked chain: the reads stay blocked and the turn stops
     same_call_repeat past the path's own blocked cap
  C  an fs.edit to that path resets the chain: the next read executes again
     and the turn recovers (goal_reached)
  D  disjoint windows (new lines every read) are legitimate paging: never
     blocked, the turn closes goal_reached
  E  (J48.1) the same varying-max_bytes loop inside a BATCH is blocked
     pre-dispatch by the per-path overlap counter and stops same_call_repeat
  F  (J48.1) alternating spellings (src/x.py vs ./src/x.py) share ONE
     normalised per-path counter: blocked after cap+1 executions total
  G  (J48.1) a shell.exec edit naming the path resets its read state

Deterministic: scripted model + stubbed gate, temp data dirs, no network.
Run: python3 tests/acceptance/d093011acec5_a_varying_max_bytes_fs_read_loop_on_one_path_is_blocked_pre_dispatch_and_unrelated_progress_does_not_reset_the_blocked_chain_but_an_edit_to_the_path_re_allows_reads.py
"""
import atexit
import json
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TMP = tempfile.mkdtemp(prefix="lr-d093-")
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
os.environ["LONGRUN_CHAT_TOOL_STEPS"] = "30"
os.environ["LONGRUN_CHAT_TOOL_ITERS"] = "60"
os.environ["LONGRUN_REPEAT_SUCCESS_CAP"] = "3"
os.environ["LONGRUN_BLOCKED_REPEAT_CAP"] = "2"
CAP, BLOCKED_CAP = 3, 2
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry  # noqa: E402
registry._external_tools = lambda: {}

from longrun.core import server          # noqa: E402
from longrun.agent import agent as A     # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: %s" % (detail,)) if detail else ""))


CONTENT = [("line %03d " % i) + ("x" * 90) for i in range(1, 301)]
PATH = "src/x.py"


def read_call(mb=None, start=None, end=None, path=None):
    args = {"path": path or PATH}
    if mb is not None:
        args["max_bytes"] = mb
    if start is not None:
        args["start_line"], args["end_line"] = start, end
    return json.dumps({"action": "tool", "tool": "fs.read", "args": args})


def shell_call(cmd):
    return json.dumps({"action": "tool", "tool": "shell", "args": {"command": cmd}})


def batch_read_call(mb):
    # Two items: a one-item batch is unwrapped to the single lane before
    # _apply_chat_batch (agent.py batch branch, len(_batch) < 2), so only a
    # multi-item batch exercises the batch lane this scenario pins. The
    # shell sibling is the constant companion item.
    return json.dumps({"action": "batch", "calls": [
        {"action": "tool", "tool": "fs.read",
         "args": {"path": PATH, "max_bytes": mb}},
        {"action": "tool", "tool": "shell",
         "args": {"command": "echo sibling"}}]})


EDIT_CALL = json.dumps({"action": "tool", "tool": "fs.edit",
                        "args": {"path": "src/x.py", "search": "line 001",
                                 "replace": "line 001 EDITED"}})


def run_turn(sid, script):
    state = {"n": 0}
    executed = []

    def fake_stream(msgs, model, role, on_delta, usage=None, cancel=None, **kw):
        text = script(state["n"])
        state["n"] += 1
        on_delta("answer", text)
        return text, "", model

    def fake_gated(tool, args, **kw):
        args = args or {}
        executed.append((tool, dict(args)))
        if tool == "fs.read":
            if args.get("start_line") is not None:
                lo = int(args["start_line"]) - 1
                hi = int(args.get("end_line") or lo + 50)
                lines = CONTENT[lo:hi]
            else:
                n = max(1, int(args.get("max_bytes") or 200) // 100)
                lines = CONTENT[:n]
            obs = "\n".join(lines)
        elif tool == "fs.edit":
            obs = "edited src/x.py"
        else:
            obs = "[shell] exit=0 backend=stub sandboxed=False\nstdout: %s" % (args.get("command") or "x")
        return {"status": "executed", "observation": obs,
                "result": {"ok": True, "exit_code": 0, "stdout": obs, "stderr": "",
                           "backend": "stub"}}

    events = []
    server.stream_with_fallback = fake_stream
    server.api_v02.gated_call = fake_gated
    server.chat_once({"id": sid, "messages": [], "workspace": ""},
                     "read src/x.py", model="mock",
                     on_delta=lambda c, t: None,
                     on_event=lambda kind, **d: events.append((kind, d)))
    return events, executed


def steers(events):
    return [d for k, d in events
            if k == "harness.inject" and "CALL BLOCKED" in (d.get("text") or "")]


def stop_reason(sid):
    sess = server.load_session(sid) or {}
    return ((sess.get("messages") or [{}])[-1]).get("stop_reason")


def reads(executed):
    return [a for t, a in executed if t == "fs.read"]


MB = [200, 400, 800, 1600, 3200, 6400, 12800, 25600]

evA, exA = run_turn("d093-A", lambda n: read_call(mb=MB[min(n, len(MB) - 1)]))
check("A1 varying-max_bytes reads execute cap+1 times, then the guard blocks pre-dispatch",
      len(reads(exA)) == CAP + 1, "reads=%d" % len(reads(exA)))
check("A2 the harness hands back a CALL BLOCKED steer for the fs.read loop",
      len(steers(evA)) >= BLOCKED_CAP, "steers=%d" % len(steers(evA)))
check("A3 the turn does NOT stop same_call_repeat past the blocked cap (abolished 2026-12-26)",
      stop_reason("d093-A") != "same_call_repeat", stop_reason("d093-A"))


def script_b(n):
    if n < 5:
        return read_call(mb=MB[n])
    if n == 5:
        return shell_call("echo other1")
    if n == 6:
        return read_call(mb=MB[5])
    if n == 7:
        return shell_call("echo other2")
    return read_call(mb=MB[6])


evB, exB = run_turn("d093-B", script_b)
check("B1 unrelated progress does not unblock the path: reads stay at cap+1 executions",
      len(reads(exB)) == CAP + 1, "reads=%d" % len(reads(exB)))
check("B2 the unrelated calls really executed between the blocked attempts",
      len([1 for t, a in exB if t == "shell.exec"]) >= 2, exB)
check("B3 the chain does NOT stop same_call_repeat past its own blocked cap (abolished 2026-12-26)",
      stop_reason("d093-B") != "same_call_repeat", stop_reason("d093-B"))


def script_c(n):
    if n < 5:
        return read_call(mb=MB[n])
    if n == 5:
        return EDIT_CALL
    if n == 6:
        return read_call(mb=MB[0])
    return "Done: read and edited."


evC, exC = run_turn("d093-C", script_c)
check("C1 the loop was steered before the edit",
      len(steers(evC)) >= 1, "steers=%d" % len(steers(evC)))
check("C2 the edit executed",
      any(t == "fs.edit" for t, a in exC), exC)
check("C3 the read after the edit executes again (cap+1 loop reads + 1 re-read)",
      len(reads(exC)) == CAP + 2, "reads=%d" % len(reads(exC)))
check("C4 the turn recovers to goal_reached, never same_call_repeat",
      stop_reason("d093-C") == "goal_reached", stop_reason("d093-C"))

WIN = [(1, 50), (51, 100), (101, 150), (151, 200), (201, 250)]


def script_d(n):
    if n < len(WIN):
        return read_call(start=WIN[n][0], end=WIN[n][1])
    return "Done: paged through."


evD, exD = run_turn("d093-D", script_d)
check("D1 disjoint windows all execute (new lines every read)",
      len(reads(exD)) == len(WIN), "reads=%d" % len(reads(exD)))
check("D2 no CALL BLOCKED steer fires on legitimate paging",
      len(steers(evD)) == 0, "steers=%d" % len(steers(evD)))
check("D3 the turn closes goal_reached",
      stop_reason("d093-D") == "goal_reached", stop_reason("d093-D"))

evE, exE = run_turn("d093-E", lambda n: batch_read_call(MB[min(n, len(MB) - 1)]))
check("E1 varying-max_bytes reads via BATCH execute cap+1 times, then block pre-dispatch",
      len(reads(exE)) == CAP + 1, "reads=%d" % len(reads(exE)))
check("E2 the batch-lane loop does NOT stop same_call_repeat past the path blocked cap (abolished 2026-12-26)",
      stop_reason("d093-E") != "same_call_repeat", stop_reason("d093-E"))


def script_f(n):
    return read_call(mb=MB[min(n, len(MB) - 1)],
                     path=PATH if n % 2 == 0 else "./" + PATH)


evF, exF = run_turn("d093-F", script_f)
check("F1 alternating path spellings share one counter: reads stop at cap+1 executions",
      len(reads(exF)) == CAP + 1, "reads=%d" % len(reads(exF)))
check("F2 the alias loop does NOT stop same_call_repeat (abolished 2026-12-26)",
      stop_reason("d093-F") != "same_call_repeat", stop_reason("d093-F"))


def script_g(n):
    if n < 5:
        return read_call(mb=MB[n])
    if n == 5:
        return shell_call("sed -i 's/line 001/line 001 EDITED/' src/x.py")
    if n == 6:
        return read_call(mb=MB[0])
    return "Done: shell-edited and re-read."


evG, exG = run_turn("d093-G", script_g)
check("G1 the loop was steered before the shell edit",
      len(steers(evG)) >= 1, "steers=%d" % len(steers(evG)))
check("G2 the read after the shell edit executes again (cap+1 loop reads + 1 re-read)",
      len(reads(exG)) == CAP + 2, "reads=%d" % len(reads(exG)))
check("G3 the turn recovers to goal_reached, never same_call_repeat",
      stop_reason("d093-G") == "goal_reached", stop_reason("d093-G"))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.stdout.flush()
sys.stderr.flush()
_verdict = 0 if all(RESULTS) else 1
try:
    shutil.rmtree(TMP, ignore_errors=True)
except Exception:
    pass
os._exit(_verdict)
