#!/usr/bin/env python3
"""cc03d68739 — read-loop autodebug registration skips progressive reads.

WHY (measured 2026-12-29 janitor round): 29 OPEN register entries were all
repeat/read-loop class, 42 suspected repeats of the 2026-12-27 closures.
`read_loop.observe` counts EVERY fs.read per path and fires a note at every
3rd read; the caller at agent.py:11743 registered an autodebug entry on
every note — including progressive varying-window reads (different lines
each time, judged NEW facts by the overlap guard: overlap<0.5 resets
`_read_overlap_n` and pops `blocked_by_path`). Those false positives kept
the register permanently open and masked real loops.

Contract pinned here:
  * progressive reads (disjoint windows, overlap<0.5, norm-repeat 0):
    READ LOOP note still fires, but NO autodebug entry is registered;
  * non-progressive reads (identical/overlapping content):
    exactly one OPEN read-loop entry is registered (prior contract kept);
  * turn still completes in both cases.

Pattern: scripted model + stubbed gate (7d665744bc05), temp data home.
Run: python3 tests/acceptance/cc03d68739_*.py
"""
import atexit
import json
import os
import re
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="lr-autodebug-progressive-")
atexit.register(lambda: shutil.rmtree(TMP, ignore_errors=True))
HOME_TMP = os.path.join(TMP, "home")
os.makedirs(HOME_TMP, exist_ok=True)
os.environ["LONGRUN_DATA_HOME"] = HOME_TMP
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
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.tools import registry  # noqa: E402

registry._external_tools = lambda: {}
from longrun.core import server  # noqa: E402

REG = os.path.join(HOME_TMP, "autodebug")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def entries(kind_slug):
    if not os.path.isdir(REG):
        return []
    return [n for n in sorted(os.listdir(REG))
            if kind_slug in n and "--FIXED" not in n and "--OBSOLETE" not in n]


def _tool(tool, args):
    return json.dumps({"action": "tool", "tool": tool, "args": args})


ANSWER = '{"action":"answer","text":"done"}'
PATH = "/x/PROGRESSIVE.md"


def run_turn(sid, script, bodies):
    """bodies: list of bodies returned per fs.read call, in order."""
    state = {"n": 0, "reads": 0}

    def fake_stream(msgs, model, role, on_delta, usage=None, cancel=None, **kw):
        text = script(state["n"])
        state["n"] += 1
        on_delta("answer", text)
        return text, "", model

    def fake_gated(tool, args, **kw):
        if tool == "fs.read":
            body = bodies[min(state["reads"], len(bodies) - 1)]
            state["reads"] += 1
        else:
            body = "ok"
        obs = "[%s] exit=0 ok=True backend=stub sandboxed=False\n%s" % (tool, body)
        return {"status": "executed", "observation": obs,
                "result": {"ok": True, "exit_code": 0, "stdout": body,
                           "stderr": "", "backend": "stub"}}

    server.stream_with_fallback = fake_stream
    server.api_v02.gated_call = fake_gated
    server.chat_once({"id": sid, "messages": [], "workspace": ""},
                     "read the file progressively", model="mock",
                     on_delta=lambda c, t: None,
                     on_event=lambda kind, **d: None)
    return state


def transcript(sid):
    sess = server.load_session(sid) or {}
    return "\n".join(str(m.get("content") or "") for m in (sess.get("messages") or []))


def window(start):
    return "\n".join("progressive line %03d with enough length" % i
                     for i in range(start, start + 10))


def read_call(start):
    return _tool("fs.read", {"path": PATH, "start_line": start, "end_line": start + 9})


# ---- A. progressive varying-window reads: note fires, NO entry -------------
starts = [1, 11, 21, 31, 41, 51]
bodies = [window(s) for s in starts]
seq = [read_call(s) for s in starts] + [ANSWER]
run_turn("prog-A1", lambda n: seq[n] if n < len(seq) else ANSWER, bodies)
check("A1 READ LOOP note still fires on progressive reads",
      "READ LOOP" in transcript("prog-A1"))
check("A2 progressive reads register NO read-loop entry",
      entries("read-loop-") == [], entries("read-loop-"))
check("A3 turn COMPLETES", "done" in transcript("prog-A1"))

# ---- B. non-progressive identical reads: exactly one entry ------------------
same = window(1)
seq2 = [read_call(1)] * 6 + [ANSWER]
run_turn("prog-B1", lambda n: seq2[n] if n < len(seq2) else ANSWER, [same] * 6)
hits = entries("read-loop-")
check("B1 identical re-reads register exactly one OPEN read-loop entry",
      len(hits) == 1, hits)
if hits:
    body = open(os.path.join(REG, hits[0]), encoding="utf-8").read()
    m = re.search(r"occurrences: (\d+)", body)
    check("B2 entry is OPEN, names path, carries count>=3",
          "status: open" in body and PATH in body
          and m and int(m.group(1)) >= 3, body[:300])
check("B3 turn COMPLETES", "done" in transcript("prog-B1"))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
