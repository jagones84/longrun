#!/usr/bin/env python3
"""5218d995e948 — a `no_progress` stop closes gracefully with the model's
report never cut mid-thought (operator, 2026-12-27).

WHY (operator: "interrupting abruptly is now the standard. Fix those demoniac
failures forever"): the live Research Lead session cc17459ac960 announced
"Ora cancello davvero i job vuoti rimasti, uno per uno" and the FACT-FREE cap
cut the turn right there — "⚠ no progress · 29 rounds · 18 steps · 5.16M tok"
— because `_blocked_stop` classed `no_progress` as blocking at BOTH relaunch
doors, so the forced close was skipped and the turn died on the harness's own
stop with no closing report. The STOP is right (the turn measured 8 fact-free
rounds); the ABRUPT END is the defect.

Contract:
  L  a fact-free spin still stops `no_progress`, but the turn takes its ONE
     closing round: the model's plain-prose REPORT is the message the chat
     persists — never the raw spin, never a bare harness error — and that
     report round runs AFTER the durable `turn.no_progress` stop.
  M  the two doors differ: the verifier BOUNCE stays SHUT for `no_progress`
     (`_blocked_stop(reason)` is True → no CONTINUE relaunch of the measured
     spin) while the FORCED CLOSE OPENS (`_blocked_stop(reason, closure=True)`
     is False → the model gets its report round).

Deterministic: scripted model + stubbed gate (pattern of ee2f020cb216),
temp dirs, no network.
Run: python3 tests/acceptance/5218d995e948_*.py
"""
import atexit
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="lr-noprog-close-")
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
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.tools import registry  # noqa: E402

registry._external_tools = lambda: {}
from longrun.core import server  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def _tool(tool, args):
    import json as _j
    return _j.dumps({"action": "tool", "tool": tool, "args": args})


READ = _tool("fs.read", {"path": "/x/rail_tree_fix.py", "max_bytes": 500})
CHUNK = "\n".join("line %03d of rail_tree_fix.py" % i for i in range(40))
# The model's own closing report — the ONLY prose it ever writes.
REPORT = ("REPORT: I re-read the same file; no new facts, nothing new to "
          "deliver. Stopping here.")


def run_turn(sid):
    """Scripted turn: re-read the SAME bytes forever, but the moment the
    forced-close injection arrives, answer with the plain-prose REPORT."""
    events = []
    calls = []           # (events_len_at_call, text)

    def fake_stream(msgs, model, role, on_delta, usage=None, cancel=None, **kw):
        joined = "\n".join(str(m.get("content") or "") for m in msgs)
        text = REPORT if "Answer the user now in plain text" in joined else READ
        calls.append((len(events), text))
        on_delta("answer", text)
        return text, "", model

    def fake_gated(tool, args, **kw):
        body = CHUNK[: int((args or {}).get("max_bytes") or 200)]
        obs = "[%s] exit=0 ok=True backend=stub sandboxed=False\n%s" % (tool, body)
        return {"status": "executed", "observation": obs,
                "result": {"ok": True, "exit_code": 0, "stdout": body,
                           "stderr": "", "backend": "stub"}}

    server.stream_with_fallback = fake_stream
    server.api_v02.gated_call = fake_gated
    server.chat_once({"id": sid, "messages": [], "workspace": ""},
                     "verify the rail tree fix file", model="mock",
                     on_delta=lambda c, t: None,
                     on_event=lambda kind, **d: events.append((kind, d)))
    return events, calls


def stop_reason(sid):
    sess = server.load_session(sid) or {}
    return ((sess.get("messages") or [{}])[-1]).get("stop_reason")


def final_text(sid):
    sess = server.load_session(sid) or {}
    return str(((sess.get("messages") or [{}])[-1]).get("content") or "")


# ---- L: the spin stops `no_progress`, but closes with the REPORT -------------
ev, calls = run_turn("noprog-close")
_sr = stop_reason("noprog-close")
check("L1 the zero-fact spin still stops no_progress",
      _sr == "no_progress", "stop=%s" % _sr)
check("L2 the durable turn.no_progress event fired",
      any(k == "turn.no_progress" for k, _d in ev),
      "events=%s" % [k for k, _d in ev][-6:])
check("L3 the chat PERSISTS the model's own closing report (not the bare stop)",
      final_text("noprog-close").strip() == REPORT,
      "final=%r" % final_text("noprog-close")[:160])
_np_at = next((i for i, (k, _d) in enumerate(ev) if k == "turn.no_progress"), -1)
check("L4 the REPORT round ran AFTER the no_progress stop (a real closing round)",
      bool(calls) and calls[-1][1] == REPORT and _np_at >= 0
      and calls[-1][0] > _np_at,
      "calls=%d last_event_len=%s stop_at=%s"
      % (len(calls), calls[-1][0] if calls else None, _np_at))

# ---- M: the two doors differ (bounce shut, closure open) --------------------
from longrun.agent import agent as _agent  # noqa: E402

check("M1 the verifier BOUNCE stays shut for no_progress (no relaunch)",
      _agent._blocked_stop("no_progress") is True)
check("M2 the FORCED CLOSE door opens for no_progress (report round)",
      _agent._blocked_stop("no_progress", closure=True) is False)
check("M3 a lifecycle blocker still shuts BOTH doors",
      _agent._blocked_stop("same_call_repeat") is True
      and _agent._blocked_stop("same_call_repeat", closure=True) is True)

npass = sum(1 for r in RESULTS if r)
print("\n%d/%d checks passed" % (npass, len(RESULTS)))
sys.exit(0 if npass == len(RESULTS) else 1)
