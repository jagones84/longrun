#!/usr/bin/env python3
"""d73b425082c8 — a truncated fs.read repeated on one path hands the model the
exact resume call in the block steer instead of re-echoing the loop window.

WHY (measured live 2026-12-26, session `telegram`, log 07:57): the model issued
`fs.read {"path": "docs/ARCHITECTURE.md", "max_bytes": 200}` of a 582735-byte
file four times; every call returned the SAME 200 bytes (`truncated: true`,
`next_start_line: 6`) with the continuation hint the model ignored, and the
pre-dispatch block steer (`_repeat_cached_note`) re-echoed that SAME window
under "The observation below is CACHED … byte-identical to what you already
hold" — re-anchoring the model on the loop window instead of advancing it. The
annotation reached the wire but was pure prose + the loop bytes; the productive
move (the NEXT window) was never named as a call.

Two defects, one class fix:
  * the truncation hint named the resume LINE but not the resume CALL — it now
    spells the exact next `fs.read` (path + start_line) so "what to do next" is
    a written call, not an inference;
  * the successful-repeat steer for a TRUNCATED read re-echoed the loop window —
    it now hands the exact resume call and DROPS the cached bytes (repeating the
    window returns the same bytes by definition).

Contract (repeat_success_cap=3, blocked_repeat_cap=2):
  A  a truncated fs.read hint spells the exact resume call (path + start_line)
  B  an identical truncated fs.read repeated on one path is blocked pre-dispatch
     (the repeat guard still fires)
  C  the block steer NAMES the exact resume call (`fs.read` + path + start_line)
  D  the block steer does NOT re-echo the cached loop window

Deterministic: one real temp file for the hint, a scripted model + stubbed gate
for the turn; temp dirs, no network.
Run: python3 tests/acceptance/d73b425082c8_*.py
"""
import atexit
import json
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")

TMP = tempfile.mkdtemp(prefix="lr-d73b-")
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
sys.path.insert(0, SRC)

from longrun.tools import tools as T        # noqa: E402
from longrun.tools import registry          # noqa: E402
registry._external_tools = lambda: {}

from longrun.core import server             # noqa: E402
from longrun.agent import agent as A        # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: %s" % (detail,)) if detail else ""))


# ── A · the truncation hint spells the resume CALL, not just the line ─────────
# `_fs_read` needs the temp dir as an allowed root (the file lives outside repo).
_orig_spec = registry.tool_spec


def _spec(name):
    if name == "fs.read":
        return {"roots": [TMP]}
    return _orig_spec(name)


registry.tool_spec = _spec

BIG = "".join("line %04d\n" % i for i in range(60))     # > CAP
HPATH = os.path.join(TMP, "arch.md")
with open(HPATH, "w", encoding="utf-8") as f:
    f.write(BIG)
res = T._fs_read({"path": HPATH, "max_bytes": 200}, None)
hint = res.get("hint") or ""
nxt = res.get("next_start_line")
check("A1 the read is truncated", res.get("truncated") is True, res.get("truncated"))
check("A2 the hint spells the resume call with path + start_line",
      ('fs.read {"path":' in hint) and ('"start_line": %s' % nxt in hint),
      hint)
check("A3 the pinned resume wording survives (max_bytes omitted / default)",
      ("continue with start_line=%d, max_bytes omitted" % nxt in hint)
      and ("default %d" % int(T.ctx_limits.get("fs_read_max_bytes")) in hint),
      hint)


# ── B/C/D · an identical truncated fs.read loop hands the resume call ─────────
PATH = "docs/ARCHITECTURE.md"
LOOP_OBS = (
    "[fs.read] exit=0 ok=True backend=stub sandboxed=False\n"
    "hint: showing 200 bytes (of 582735); continue with start_line=6, "
    "max_bytes omitted — default 65536\n"
    "content: # Longrun Architecture\n"
    'result: {"bytes": 200, "truncated": true, "total_bytes": 582735, '
    '"next_start_line": 6}'
)
READ = json.dumps({"action": "tool", "tool": "fs.read",
                   "args": {"path": PATH, "max_bytes": 200}})
ANSWER = '{"action":"answer","text":"done"}'


def run_turn(sid, script):
    state = {"n": 0}
    executed = []

    def fake_stream(msgs, model, role, on_delta, usage=None, cancel=None, **kw):
        text = script(state["n"])
        state["n"] += 1
        on_delta("answer", text)
        return text, "", model

    def fake_gated(tool, args, **kw):
        executed.append((tool, dict(args or {})))
        return {"status": "executed", "observation": LOOP_OBS,
                "result": {"ok": True, "exit_code": 0, "stdout": LOOP_OBS,
                           "stderr": "", "backend": "stub", "truncated": True,
                           "total_bytes": 582735, "next_start_line": 6}}

    events = []
    server.stream_with_fallback = fake_stream
    server.api_v02.gated_call = fake_gated
    server.chat_once({"id": sid, "messages": [], "workspace": ""},
                     "read the architecture doc", model="mock",
                     on_delta=lambda c, t: None,
                     on_event=lambda kind, **d: events.append((kind, d)))
    return events, executed


def script(n):
    return READ if n < 8 else ANSWER


ev, ex = run_turn("d73b-turn", script)
steers = [d.get("text") or "" for k, d in ev
          if k == "harness.inject" and "CALL BLOCKED" in (d.get("text") or "")]
check("B1 the repeat guard fired for the truncated fs.read loop", bool(steers),
      "exec=%d steers=%d" % (len(ex), len(steers)))
joined = "\n".join(steers)
check("C1 the block steer names the exact resume call (tool + path + start_line)",
      ("fs.read" in joined) and (PATH in joined) and ('"start_line": 6' in joined),
      joined[:400])
check("D1 the block steer does NOT re-echo the cached loop window",
      "The observation below is CACHED" not in joined, joined[:400])

npass = sum(1 for r in RESULTS if r)
print("\n%d/%d checks passed" % (npass, len(RESULTS)))
sys.exit(0 if npass == len(RESULTS) else 1)
