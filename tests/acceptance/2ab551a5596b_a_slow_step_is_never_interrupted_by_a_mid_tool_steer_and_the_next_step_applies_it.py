#!/usr/bin/env python3
"""2ab551a5596b — a SLOW step is never interrupted by a mid-tool steer; the NEXT step applies it.

WHY (orchestrator protocol, live test S1/S2, 2026-12-23): the protocol says inbound
text is applied cooperatively at the next STEP boundary — never mid-tool, never by
killing the in-flight step — and a message NEVER aborts a turn. A natural routed
model CANNOT be forced to hold a long turn (measured: the harness backgrounds long
shell commands, `tools.py:323 _WAIT_POLL_CAP_SECS=120` / `:450 bgjobs.start`, so one
`sleep(20)` gives a 9 s turn; and the routed models batch or ignore multi-step slow
tasks), so the mid-turn window is proven HERE with a SCRIPTED model driving the REAL
loop (`server.chat_once`), the same technique pin `bbd56a895e0d` already uses for the
A10 guard.

Contract proven:
  A  a steer pushed WHILE a tool step is executing does NOT interrupt that step: the
     step runs to completion (its observation returns) and the turn continues
  B  the steer is applied at the NEXT boundary (`chat.steer` event, `applied=True`;
     a `steer_redirect` also carries `redirect=True`) — never retroactively
  C  the turn is NEVER aborted by the message; it closes normally
  D  an ordinary `user_msg` pushed mid-tool behaves the same (S1)

Deterministic: scripted model + stubbed gate whose FIRST call sleeps (the deliberate
slow step) while a background thread pushes the event; temp data dirs, no network.
Run: python3 tests/acceptance/2ab551a5596b_a_slow_step_is_never_interrupted_by_a_mid_tool_steer_and_the_next_step_applies_it.py
"""
import atexit
import os
import shutil
import sys
import tempfile
import threading
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TMP = tempfile.mkdtemp(prefix="lr-2ab55-")
atexit.register(lambda: shutil.rmtree(TMP, ignore_errors=True))
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "GRAPH_DIR", "EDITS_DIR", "RUNS_DIR",
           "WORKSPACES_ROOT", "THREADS_DIR", "DATA_DIR", "COSTS_DIR"):
    _p = os.path.join(TMP, _k.lower())
    os.environ["LONGRUN_" + _k] = _p
    os.makedirs(_p, exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_OFFLINE"] = "1"
os.environ["LONGRUN_CHAT_TOOL_STEPS"] = "20"
os.environ["LONGRUN_CHAT_TOOL_ITERS"] = "40"
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry  # noqa: E402
registry._external_tools = lambda: {}

from longrun.core import server          # noqa: E402 — breaks the import cycle
from longrun.util import steering        # noqa: E402
from longrun.util import session_inbox as _sib  # noqa: E402

RESULTS = []
SLOW_SECS = 1.2


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: %s" % (detail,)) if detail else ""))


SLOW = '{"action":"tool","tool":"shell","args":{"command":"echo SLOW"}}'
NEXT = '{"action":"tool","tool":"shell","args":{"command":"echo NEXT"}}'


def run_turn(sid, inject_kind, inject_text):
    """Drive ONE real turn. The FIRST tool call sleeps (the slow step); a background
    thread pushes the inbound event (kind/text) WHILE that step is executing.

    Returns (events, executed, slow_elapsed).
    """
    state = {"n": 0}
    executed = []
    events = []
    slow_elapsed = {"t": 0.0}

    def fake_stream(msgs, model, role, on_delta, usage=None, cancel=None, **kw):
        text = SLOW if state["n"] == 0 else (NEXT if state["n"] == 1 else "Done: SLOW then NEXT.")
        state["n"] += 1
        on_delta("answer", text)
        return text, "", model

    def fake_gated(tool, args, **kw):
        idx = len(executed)
        cmd = (args or {}).get("command") or ""
        if idx == 0:
            def _push():
                time.sleep(0.15)
                if inject_kind in _sib.STEER_KINDS:
                    steering.push_steer(sid, inject_text, kind=inject_kind)
                else:
                    _sib.append(sid, inject_kind, text=inject_text)
            threading.Thread(target=_push, daemon=True).start()
            t0 = time.time()
            time.sleep(SLOW_SECS)                 # the deliberate SLOW STEP
            slow_elapsed["t"] = time.time() - t0
        executed.append("%s:%s" % (tool, cmd))
        return {"status": "executed",
                "observation": "[shell] exit=0 backend=stub sandboxed=False\nstdout: %s" % cmd,
                "result": {"ok": True, "exit_code": 0, "stdout": cmd, "stderr": "",
                           "backend": "stub"}}

    server.stream_with_fallback = fake_stream
    server.api_v02.gated_call = fake_gated
    server.chat_once({"id": sid, "messages": [], "workspace": ""},
                     "run the slow step then the next one", model="mock",
                     on_delta=lambda c, t: None,
                     on_event=lambda kind, **d: events.append((kind, dict(d, _exec=len(executed)))))
    return events, executed, slow_elapsed["t"]


def applied(events, text, redirect=None):
    for k, d in events:
        if k == "chat.steer" and d.get("applied") and (d.get("text") or "") == text:
            if redirect is None or bool(d.get("redirect")) is redirect:
                return d
    return None


def last_meta(sid):
    sess = server.load_session(sid) or {}
    return (sess.get("messages") or [{}])[-1]


# ---- S2: a steer_redirect pushed mid-tool -----------------------------------
ev, ex, el = run_turn("s1s2-A", "steer_redirect", "REDIRECT-MARKER")
check("S2-A1 the slow step ran to COMPLETION (never interrupted) — elapsed >= the sleep",
      el >= SLOW_SECS - 0.05, "elapsed=%.2f" % el)
check("S2-A2 the loop CONTINUED after the steer (the NEXT step ran too)",
      ex == ["shell.exec:echo SLOW", "shell.exec:echo NEXT"], ex)
check("S2-A3 the steer_redirect was applied at the boundary (applied+redirect)",
      applied(ev, "REDIRECT-MARKER", redirect=True) is not None)
check("S2-A4 the turn was NEVER aborted", last_meta("s1s2-A").get("stop_reason") != "aborted",
      last_meta("s1s2-A").get("stop_reason"))
check("S2-A5 the turn closed with prose (normal close)",
      bool((last_meta("s1s2-A").get("content") or "").strip()))
check("S2-A6 the steer was applied at a STEP BOUNDARY, after the slow step ran "
      "(never mid-tool) — the applied event saw >= 1 executed step",
      (applied(ev, "REDIRECT-MARKER", redirect=True) or {}).get("_exec", 0) >= 1,
      "_exec=%s" % ((applied(ev, "REDIRECT-MARKER", redirect=True) or {}).get("_exec"),))

# ---- S1: an ordinary user_msg pushed mid-tool ------------------------------
ev2, ex2, el2 = run_turn("s1s2-B", "user_msg", "EXTRA-MARKER")
check("S1-B1 the slow step completed and the loop continued (no interrupt)",
      ex2 == ["shell.exec:echo SLOW", "shell.exec:echo NEXT"], ex2)
check("S1-B2 the user_msg was applied at the boundary (applied=True)",
      applied(ev2, "EXTRA-MARKER") is not None)
check("S1-B3 the turn was NEVER aborted by the message",
      last_meta("s1s2-B").get("stop_reason") != "aborted",
      last_meta("s1s2-B").get("stop_reason"))
check("S1-B4 the turn closed normally with prose",
      bool((last_meta("s1s2-B").get("content") or "").strip()))
check("S1-B5 the applied event is a plain steer (no redirect flag)",
      applied(ev2, "EXTRA-MARKER") is not None
      and applied(ev2, "EXTRA-MARKER").get("redirect") is None)
check("S1-B6 the user_msg was applied at a STEP BOUNDARY, after the slow step ran "
      "(never mid-tool) — the applied event saw >= 1 executed step",
      (applied(ev2, "EXTRA-MARKER") or {}).get("_exec", 0) >= 1,
      "_exec=%s" % ((applied(ev2, "EXTRA-MARKER") or {}).get("_exec"),))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
