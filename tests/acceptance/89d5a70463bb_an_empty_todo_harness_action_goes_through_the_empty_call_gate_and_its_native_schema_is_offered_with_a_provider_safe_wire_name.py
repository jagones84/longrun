#!/usr/bin/env python3
"""89d5a70463bb — an empty todo harness action reaches the EMPTY-CALL GATE.

WHY (operator screenshot, 2026-12-17): the Agents panel showed a turn whose two
first cards were `todo.update input {"steps": []}` -> "no steps received", in a
session that had JUST written a 5-step plan. The raw transcript
(`data/sessions/architect.json:850`) carries what the model really emitted:

    {"action": "tool", "tool": "todo.update", "args": {}, "_native": true}

TWO defects, both measured on HEAD ca2a9a42:

A. `todo.write`/`todo.update` are HARNESS ACTIONS, applied by the loop — NOT
   registry tools. `_native_tool_schemas()` therefore never offers them (23
   schemas, none of them todo.*), so a flash model emits the native call with
   `arguments={}`, exactly like the 2026-12-10 `git.note_add` / 2026-12-16
   `agentcall.launch` loops.
B. The harness-action branch (agent.py:~8590/8625) runs BEFORE the empty-call
   gate (agent.py:~8867), so `_empty_call_note` / `_offer_native_schema` never
   run for `todo.*`. The empty call is dispatched into
   `_apply_chat_todo_updates`, which FABRICATES `{"steps": []}` in the card and
   answers a bare "no steps received" — no required-payload template, no schema
   offer, and `_native` is stripped by `normalize_action`, so even the cause
   would have been lost.

C. The schema builder `_harness_action_openai("todo.update")` names the function
   `todo.update` — a DOTTED name. OpenAI/DeepSeek reject that with `400 Invalid
   'tools[0].function.name'` (pinned by 06799a9a0ea2 G1); the registry always
   sends the `__` spelling. Offering this schema would break the NEXT request.

Deterministic, no live model, no network, no server.
"""
import os
import re
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-empty-todo-")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITIONS_DIR", "RUNS_DIR", "GRAPH_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import agent as A            # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


# ---- A: the origin marker survives the harness-action unwrap ---------------
_raw = A.normalize_action({"action": "tool", "tool": "todo.update",
                           "args": {}, "_native": True})
check("A1 _native survives normalize_action for a HARNESS ACTION",
      _raw.get("_native") is True, _raw)
check("A2 it is still the todo.update action", _raw.get("action") == "todo.update", _raw)
_mal = A.normalize_action({"action": "tool", "tool": "todo.write", "args": {},
                           "_native": True, "args_error": '{"todos": [{"lab'})
check("A3 args_error survives too (malformed vs empty are different causes)",
      _mal.get("args_error") == '{"todos": [{"lab', _mal)


# ---- B: the empty payload is TAUGHT, not dispatched ------------------------
_note = A._empty_call_note("todo.update", {}, _raw, native_offered=True)
check("B1 the empty todo.update is taught its REQUIRED payload",
      bool(_note) and "`steps` (array)" in _note, _note[:200])
check("B2 ... and says the schema is in the native list NOW",
      "native list now" in _note, _note[:250])
check("B3 the template names the real shape",
      '{"action":"tool","tool":"todo.update","args":{"steps": <array>}}' in _note, _note)
check("B4 todo.write is taught `todos` the same way",
      "`todos` (array)" in A._empty_call_note("todo.write", {}, _mal,
                                              native_offered=True))
check("B5 a NON-empty todo.update is untouched (no regression)",
      A._empty_call_note("todo.update", {"steps": [{"id": "n1", "status": "doing"}]},
                         {"action": "todo.update"}) == "")


# ---- C: the offered schema has a PROVIDER-SAFE wire name ------------------
_sch = A._harness_action_openai("todo.update")
_name = ((_sch or {}).get("function") or {}).get("name") or ""
check("C1 the native schema name matches the provider pattern (and its 64-char bound)",
      bool(re.match(r"^[a-zA-Z0-9_-]{1,64}$", _name)), _name)
check("C2 the schema still REQUIRES steps",
      bool(_sch) and (_sch["function"]["parameters"].get("required") == ["steps"]), _sch)
check("C3 todo.write's schema name is provider-safe too",
      bool(re.match(r"^[a-zA-Z0-9_-]{1,64}$",
                    ((A._harness_action_openai("todo.write") or {}).get("function") or {})
                    .get("name") or "")))
check("C4 the wire name decodes back to the harness action",
      A.normalize_action({"action": "tool", "tool": _name,
                          "args": {"steps": []}}).get("action") == "todo.update",
      A.normalize_action({"action": "tool", "tool": _name, "args": {"steps": []}}))


# ---- D: the gate is wired BEFORE the todo branch (source order) -----------
_src = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
            encoding="utf-8").read()
_gate = _src.find("# HARNESS-ACTION EMPTY PAYLOAD")
_todo_branch = _src.find('if isinstance(act, dict) and act.get("action") == "todo.write"')
_tool_gate = _src.find("_empty_note = _empty_call_note(tool, args, act")
check("D1 the harness-action empty-payload gate exists", _gate != -1)
check("D2 it runs BEFORE the todo.write branch (or it can never fire)",
      0 <= _gate < _todo_branch, (_gate, _todo_branch))
check("D3 the tool lane's own gate is still in place (pin G1 of 93786fba7b9a)",
      _tool_gate != -1 and _gate < _tool_gate, (_gate, _tool_gate))


# ---- E: no fabricated `{"steps": []}` card for an empty call --------------
_sess = {"id": "89d5a70463bb", "messages": []}
_ev = []


def _on(kind, **kw):
    _ev.append((kind, kw))


try:
    from longrun.plan import taskgraph
    _g = taskgraph.ensure(_sess["id"], session_id=_sess["id"])
    taskgraph.add_node(_g, "an open step", status="todo")
except Exception:  # noqa: BLE001
    pass
_n, _errs = A._apply_chat_todo_updates(_sess, {"action": "todo.update", "steps": []}, _on)
_cards = [kw for k, kw in _ev if k == "tool.call" and kw.get("tool") == "todo.update"]
check("E1 the function-level refusal is kept (empty list is never a success)",
      _n == 0 and bool(_errs), _errs)
check("E2 ... and it says what to send",
      bool(_errs) and "steps" in str(_errs[0]), _errs[:1])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
