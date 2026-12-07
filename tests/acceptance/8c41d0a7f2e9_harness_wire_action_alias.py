#!/usr/bin/env python3
"""8c41d0a7f2e9 — a harness action spelled in WIRE form is the SAME action.

2026-12-07 (operator: "nella tua stessa chat vedo l'harness che dice RETRY — user a
zonzo senza effettivi errori, vedi la tua stessa chat"). Measured in session
`sess-x`, from the live event log: four bounce-retries in one turn, three of them
the SAME mistake repeated:

    {"action": "tool", "tool": "todo__write", ...}   x3
    {"action": "tool", "tool": "tool__status", ...}
    {"action": "bash", "args": {"command": "x"}}

each answered by the identical "That was not a valid action" retry text. The cause:
the provider's native tool API rejects a dot in `function.name`, so the harness
sends `todo.write` as `todo__write` on the wire, and a model that has SEEN that
list echoes the wire spelling back in its TEXTUAL JSON. `_decode_wire_tool`
rescues that for REGISTRY tools; a harness action is not in the registry, so the
rescuer could not reach it and the call bounced.

  A  every wire spelling of a harness TODO action normalises to the dotted form
  B  the dotted form still works (nothing was replaced, only added)
  C  an UNRELATED name is NOT rewritten into a harness action (no over-reach)
  D  the alias table is the ONE mechanism (no second rescue path added)

Deterministic, offline: imports the parser and calls it. No model, no network.
Run: python3 tests/acceptance/8c41d0a7f2e9_harness_wire_action_alias.py
"""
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


# ---- A: the wire spelling is decoded into the canonical harness action ------
check("A1 todo__write normalises to todo.write",
      A.normalize_action({"action": "todo__write", "todos": [{"label": "x"}]})
      .get("action") == "todo.write")
check("A2 todo__update normalises to todo.update",
      A.normalize_action({"action": "todo__update", "steps": []})
      .get("action") == "todo.update")
check("A3 todo__replan normalises to todo.replan",
      A.normalize_action({"action": "todo__replan", "note": "why"})
      .get("action") == "todo.replan")

# ---- B: the canonical spelling is untouched --------------------------------
for _dotted in ("todo.write", "todo.update", "todo.replan"):
    check("B %s still maps to itself" % _dotted,
          A.normalize_action({"action": _dotted}).get("action") == _dotted)

# ---- C: no over-reach — an unrelated wire name is NOT a harness action -----
_other = A.normalize_action({"action": "fs__read", "path": "/tmp/x"}).get("action")
check("C1 fs__read is NOT rewritten into a todo action",
      _other not in ("todo.write", "todo.update", "todo.replan"), _other)
_junk = A.normalize_action({"action": "not__a_todo"}).get("action")
check("C2 an unknown wire name stays unknown",
      _junk == "not__a_todo", _junk)

# ---- D: ONE mechanism — the alias table ------------------------------------
check("D1 the wire spellings live in the SAME alias table, not a second path",
      A._TODO_ACTION_ALIASES.get("todo__write") == "todo.write"
      and A._TODO_ACTION_ALIASES.get("write_todos") == "todo.write",
      sorted(A._TODO_ACTION_ALIASES))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
