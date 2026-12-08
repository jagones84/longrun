#!/usr/bin/env python3
"""7a6a9437e03e — a todo harness action resolves in EVERY spelling, not one table.

2026-12-08 (operator, screenshot of the `architect` chat: "what made wrong in that
specific line, i cant see any tool call or err"): the harness answered

    [harness] That was not a valid action. You emitted:
    {"action": "tool", "tool": "todo__create", "args": {"todos": [...]}}
    … Did you mean: git.tag_create, job.create, team.create ?

The model had asked to CREATE the task list, which is `todo.write`. The alias table
knew `todo__write` / `todo__update` / `todo__replan` (8c41d0a7f2e9), but not the
verb a model actually types — `create`. Measured in 19 session logs: `todo__create`,
`todo_create`, `todo.create`. Every one bounced and cost a whole model round-trip,
and the only suggestions were tools whose VERB is "create" in another namespace.

  A  the measured shape (operator screenshot) reaches todo.write, args hoisted
  B  every spelling family resolves: wire, flat, dotted, verb-first
  C  the no-"action" envelope resolves too
  D  an action-field spelling with the payload in `args` unwraps to the action
  E  NO over-reach: todo.list / todo.delete / a real tool / junk are untouched
  F  the retry note for an unresolved todo name LEADS with the todo harness actions
  G  the whole parse lane (extract_action) delivers the canonical action

Deterministic, offline: imports the parser and calls it. No model, no network.
Run: python3 tests/acceptance/7a6a9437e03e_a_todo_harness_action_resolves_in_every_spelling_create_write_update_replan.py
"""
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import agent as A  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


_TODOS = [{"label": "pin the alias family", "deps": []}]

# ---- A: the MEASURED shape, byte for byte --------------------------------
_measured = {"action": "tool", "tool": "todo__create", "args": {"todos": _TODOS}}
_a = A.normalize_action(json.loads(json.dumps(_measured)))
check("A1 the operator's todo__create is todo.write, not a bounce",
      _a.get("action") == "todo.write", _a)
check("A2 the todos are HOISTED to the top level (the handler reads them there)",
      _a.get("todos") == _TODOS and "args" not in _a, _a)

# ---- B: every spelling family --------------------------------------------
for _spelling in ("todo__create", "todo_create", "todo.create", "create_todos"):
    _r = A.normalize_action({"action": "tool", "tool": _spelling,
                             "args": {"todos": _TODOS}})
    check("B %s -> todo.write" % _spelling, _r.get("action") == "todo.write", _r)
for _spelling, _want in (("todo__update", "todo.update"),
                         ("todo_update", "todo.update"),
                         ("todo.mark", "todo.update"),
                         ("todo__replan", "todo.replan"),
                         ("todo_replan", "todo.replan"),
                         ("todo.revise", "todo.replan")):
    _r = A.normalize_action({"action": _spelling, "note": "x"})
    check("B %s -> %s" % (_spelling, _want), _r.get("action") == _want, _r)

# ---- C: no "action" key, the name still says what it is -------------------
_r = A.normalize_action({"tool": "todo__create", "args": {"todos": _TODOS}})
check("C1 a bare tool envelope resolves to todo.write",
      _r.get("action") == "todo.write" and _r.get("todos") == _TODOS, _r)

# ---- D: the action itself spelled non-canonically, payload in `args` ------
_r = A.normalize_action({"action": "todo.create", "args": {"todos": _TODOS},
                         "thought": "plan first"})
check("D1 the action field + args dict unwraps to todo.write",
      _r.get("action") == "todo.write" and _r.get("todos") == _TODOS, _r)
check("D2 the thought survives the unwrap", _r.get("thought") == "plan first", _r)

# ---- E: no over-reach ----------------------------------------------------
for _junk in ("todo.list", "todo.delete", "not__a_todo"):
    _r = A.normalize_action({"action": "tool", "tool": _junk, "args": {}})
    check("E1 %s is NOT invented into a harness action" % _junk,
          _r.get("action") == "tool" and _r.get("tool") == _junk, _r)
_r = A.normalize_action({"action": "tool", "tool": "fs.read",
                         "args": {"path": "a.py"}})
check("E2 a real tool call is untouched",
      _r == {"action": "tool", "tool": "fs.read", "args": {"path": "a.py"}}, _r)

# ---- F: a rejection LEADS with the real destinations ----------------------
_note = A._invalid_action_note({"action": "tool", "tool": "todo.list", "args": {}})
_line = next((l for l in _note.splitlines() if "Did you mean" in l), "")
check("F1 the todo actions are offered for a todo name",
      "todo.write" in _line or "todo.update" in _line, _line)
check("F2 the suggestions LEAD with a todo action, not git.tag_create",
      bool(_line) and _line.split(":")[-1].strip().startswith("todo."), _line)

# ---- G: the parse LANE, not only the normaliser ---------------------------
_lane = A.extract_action(json.dumps(_measured))
check("G1 extract_action delivers the canonical action",
      isinstance(_lane, dict) and _lane.get("action") == "todo.write", _lane)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
