#!/usr/bin/env python3
"""df6e1781dbca — a KNOWN harness action written in the tool envelope is unwrapped (2026-11-29).

Measured on session `b7329cccf94c` ("Head of Longrun Testing"): the model closed its
task list with

    {"action":"todo.update","args":{"steps":[{"id":"n787","status":"done",…}]}}

and the harness DROPPED it. `normalize_action` unwrapped a nested `args` only for the
TOOL spelling (`{"tool":"todo.update","args":…}`); a KNOWN harness action written as
`action` + nested `args` fell through unchanged, the handler read no top-level `steps`,
answered "no steps received", the plan never advanced, and the finish gate rejected
every final answer — the lead looped instead of delivering its multi-step delegation.
The same model emitted three other shapes that all worked (`{"action":"tool","tool":
"todo.update",…}`, top-level `steps`, a DSML invoke); only this one was lost. The number
of `todo.update` calls grows with the step count, so a large delegated job is almost
certain to hit it.

Deterministic: no live model, no network, no server.
Run: python3 tests/acceptance/df6e1781dbca_harness_action_envelope.py
"""
import json
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1334-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_EDITS_DIR"] = os.path.join(TMP, "edits")
os.environ["LONGRUN_RUNS_DIR"] = os.path.join(TMP, "runs")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_PROJECTS_DIR"] = os.path.join(TMP, "projects")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.plan import taskgraph             # noqa: E402
from longrun.tools import registry             # noqa: E402
from longrun.core import server                # noqa: E402,F401 — breaks the import cycle
from longrun.agent import agent as A           # noqa: E402

registry._external_tools = lambda: {}
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def _n(act):
    return A.normalize_action(json.loads(json.dumps(act)))


# ---- H. a KNOWN harness action nested in `args` is lifted to the top level ----
_tu = _n({"action": "todo.update", "args": {"steps": [{"id": "n787", "status": "done"}]}})
check("H1 todo.update + nested args unwraps to a top-level step list",
      _tu.get("action") == "todo.update"
      and _tu.get("steps") == [{"id": "n787", "status": "done"}], _tu)

_tw = _n({"action": "todo.write", "args": {"todos": [{"id": "n1", "text": "x"}]}})
check("H2 todo.write + nested args unwraps to a top-level todo list",
      _tw.get("action") == "todo.write" and _tw.get("todos"), _tw)

_tr = _n({"action": "todo.replan", "args": {"note": "scope changed"}})
check("H3 todo.replan + nested args unwraps its note",
      _tr.get("action") == "todo.replan" and _tr.get("note") == "scope changed", _tr)

_dp = _n({"action": "dispatch", "args": {"agent": "A50", "aim": "install univer"}})
check("H4 retired dispatch + nested args still funnels to the retired branch (use agentcall)",
      _dp.get("action") == "dispatch" and _dp.get("agent") == "A50"
      and _dp.get("aim") == "install univer", _dp)

_sa = _n({"action": "subagent", "args": {"agent": "A52", "goal": "write the test"}})
check("H5 subagent + nested args keeps the goal",
      _sa.get("action") == "subagent" and _sa.get("goal") == "write the test", _sa)

_bc = _n({"action": "batch", "args": {"calls": [{"tool": "fs.read", "args": {}}]}})
check("H6 batch + nested args unwraps its call list",
      _bc.get("action") == "batch" and isinstance(_bc.get("calls"), list)
      and bool(_bc["calls"]), _bc)

# ---- N. nothing that ALREADY worked may change ----
_tool = _n({"action": "tool", "tool": "fs.read", "args": {"path": "a"}})
check("N1 a well-formed tool call is unchanged",
      _tool.get("action") == "tool" and _tool.get("tool") == "fs.read"
      and _tool.get("args") == {"path": "a"}, _tool)

_top = _n({"action": "todo.update", "steps": [{"id": "n1", "status": "done"}]})
check("N2 a top-level harness action is unchanged",
      _top.get("action") == "todo.update" and _top.get("steps"), _top)

_env = _n({"tool": "todo.update", "args": {"steps": [{"id": "n1", "status": "done"}]}})
check("N3 the tool-envelope harness spelling still coerces (e1d74b2a55ab X3)",
      _env.get("action") == "todo.update" and _env.get("steps"), _env)

_bare = _n({"steps": [{"id": "n1", "status": "done"}]})
check("N4 the bare payload is still coerced by shape",
      _bare.get("action") == "todo.update" and _bare.get("steps"), _bare)

_unk = _n({"action": "set_todos", "steps": [{"id": "n1"}]})
check("N5 an unknown action with a steps payload is still coerced",
      _unk.get("action") == "todo.update" and _unk.get("steps"), _unk)

_alias = _n({"action": "update_todos", "args": {"steps": [{"id": "n1"}]}})
check("N6 a pre-namespace alias with nested args canonicalises to todo.update",
      _alias.get("action") == "todo.update" and _alias.get("steps"), _alias)


# ---- E. END TO END: the nested shape actually MOVES the step ----
def _sess(sid):
    return {"id": sid, "messages": [], "workspace": ""}


def _node(sid):
    g = taskgraph.ensure(sid, session_id=sid)
    return taskgraph.add_node(g, "a delegated step", status="doing")


_sid = "v1334-nested"
_nid = _node(_sid)["id"]
_raw = {"action": "todo.update",
        "args": {"steps": [{"id": _nid, "status": "done", "evidence": "delivered"}]}}
_norm = A.normalize_action(json.loads(json.dumps(_raw)))
_changed, _errs = A._apply_chat_todo_updates(_sess(_sid), _norm, lambda *a, **k: None)
_stored = taskgraph.find(taskgraph.load(_sid), node_id=_nid)
check("E1 the nested-args update CLOSES the step end to end (the session bug)",
      _changed == 1 and not _errs and _stored.get("status") == "done",
      (_changed, _errs, _stored.get("status")))


# ---- F. HA-2: a benign non-zero exit is NOT also labelled "Tool FAILED" ----
# Measured msg 636 of session b7329cccf94c: `grep` found nothing (exit=1) and the
# SAME observation carried the tool's own "a non-zero status is the ANSWER, not a
# fault" hint (`tools._status_hint`) AND the chat note "Tool shell.exec FAILED —
# this is NOT a result". A genuine failure (stderr present) must keep the note.
_ERROR_MARK = "FAILED — this is NOT a result"
CALL_SHELL = '{"action":"tool","tool":"shell.exec","args":{"command":"grep x f"}}'


def _run_turn(sid, gate, script):
    state = {"n": 0}

    def fake_stream(msgs, model, role, on_delta, usage=None, cancel=None, **kw):
        text = script(state["n"])
        state["n"] += 1
        on_delta("answer", text)
        return text, "", model

    events = []
    server.stream_with_fallback = fake_stream
    server.api_v02.gated_call = lambda tool, args, **kw: gate()
    server.chat_once({"id": sid, "messages": [], "workspace": ""}, "go", model="mock",
                     on_delta=lambda c, t: None,
                     on_event=lambda kind, **d: events.append((kind, d)))
    return [d.get("text") or "" for k, d in events if k == "harness.inject"]


_BENIGN_HINT = ("exit 1 with output and no error text: for a lookup that found "
                "nothing (`grep` with no match…) a non-zero status is the ANSWER, "
                "not a fault — read the output above.")


def _benign_gate():
    obs = ("[shell.exec] exit=1 ok=False backend=stub sandboxed=False\n"
           "hint: " + _BENIGN_HINT + "\nstdout: (no matches)")
    return {"status": "executed", "observation": obs,
            "result": {"ok": False, "exit_code": 1, "stdout": "(no matches)",
                       "hint": _BENIGN_HINT, "backend": "stub"}}


def _genuine_gate():
    err = "python3: command not found"
    obs = ("[shell.exec] exit=127 ok=False backend=stub sandboxed=False\n"
           "stderr: " + err)
    return {"status": "executed", "observation": obs,
            "result": {"ok": False, "exit_code": 127, "stdout": "", "stderr": err,
                       "backend": "stub"}}


_f_benign = _run_turn("v1334-benign", _benign_gate,
                      lambda n: CALL_SHELL if n == 0 else "ho finito")
check("F1 a benign non-zero exit is NOT labelled 'FAILED — this is NOT a result'",
      not any(_ERROR_MARK in t for t in _f_benign), _f_benign[-2:])
check("F2 the benign result still reaches the model WITH its own hint",
      any(_BENIGN_HINT in t for t in _f_benign), _f_benign[-2:])
check("F4 the failure-stop closure does NOT fire on a benign exit either",
      not any("your LAST tool call FAILED" in t for t in _f_benign), _f_benign[-2:])

_f_genuine = _run_turn("v1334-genuine", _genuine_gate,
                       lambda n: CALL_SHELL if n == 0 else "ho finito")
check("F3 a genuine failure (stderr present) KEEPS the 'FAILED' note (no regression)",
      any(_ERROR_MARK in t for t in _f_genuine), _f_genuine[-2:])


# ---- F5/F6: a RAISED tool error must not leave `_benign_exit` unbound ----
# The flag is set only when the tool EXECUTED; on the `except` branch `gated_call`
# raised and the assignment is never reached — so it must be initialised per
# iteration, or the failure path below raises NameError and kills the turn.
def _raising_gate():
    raise RuntimeError("gated_call blew up")


try:
    _f_raise = _run_turn("v1334-raise", _raising_gate,
                         lambda n: CALL_SHELL if n == 0 else "ho finito")
    _raise_ok = True
except Exception as _e:  # noqa: BLE001 — the whole point is that nothing escapes
    _raise_ok = False
    _f_raise = ["%s: %s" % (type(_e).__name__, _e)]
check("F5 a RAISED tool error does not crash the turn (no unbound _benign_exit)",
      _raise_ok, _f_raise[-2:])
check("F6 a raised tool error KEEPS the 'FAILED' framing",
      _raise_ok and any(_ERROR_MARK in t for t in _f_raise), _f_raise[-2:])

print("---")
okc = sum(results)
print("\nv1334: %d/%d PASS" % (okc, len(results)))
sys.exit(0 if okc == len(results) else 1)
