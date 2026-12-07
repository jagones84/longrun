#!/usr/bin/env python3
"""f4a6829bb4e1 — a harness ACTION must never be reported as an "unknown tool".

Live report 2026-12-04 (operator, session `5033e643711a`): the agent could not close
its own task list, saying `todo.update` answers `unknown tool`. The plan actions
(`todo.write`/`todo.update`/`todo.replan`) are HARNESS ACTIONS applied by the agent
loop (`apply_chat_todos` / `normalize_action`), NOT registry tools — but
`self.tools {tool:"todo.update"}`, the discovery surface the prompt points at, read
ONLY the registry, so it answered `unknown tool` and the model concluded the todo
namespace did not exist. Measured 25 times across 6 sessions, including real agents
(Master A8, A54, A52, A11).

  A  the discovery answer  — a harness action answers ok + its exact shape
  B  no regression         — a real tool keeps its normal answer; a genuinely
                             unknown name still answers `unknown tool`
  C  the hint is actionable — it says to emit TOP-LEVEL JSON
  D  the dead config is gone — `_NATIVE_PRIORITY`/`openai_tools` no longer pretend
                             the todo actions are native tools (they were filtered)
  E  the route still works  — the harness still coerces a native `todo.update` call
                             to the plan action

Deterministic, offline, no external MCP.
Run: python3 tests/acceptance/f4a6829bb4e1_harness_action_discovery.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="v1522-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
for d in ("data", "cfg", "sessions"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import diag             # noqa: E402
from longrun.tools import registry as REG  # noqa: E402
from longrun.agent import agent as A       # noqa: E402

REG._external_tools = lambda: {}           # never spawn a configured MCP server

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:400]) if detail and not ok else ""))


# ---- A. the discovery answer for a harness action --------------------------
for name in ("todo.update", "todo.write", "todo.replan"):
    r = diag.tools_report(tool=name)
    check("A1 %s answers ok (not 'unknown tool')" % name, r.get("ok") is True, r)
    check("A2 %s is reported as a harness action, not a registry tool" % name,
          (r.get("harness_action") or {}).get("registry_tool") is False
          and (r.get("harness_action") or {}).get("name") == name, r)

_r = diag.tools_report(tool="todo.update")
_shape = ((_r.get("harness_action") or {}).get("shape") or "")
check("A3 the todo.update shape names steps + evidence",
      "steps" in _shape and "evidence" in _shape and "todo.update" in _shape, _shape)
check("A4 the todo.write shape names todos",
      "todos" in ((diag.tools_report(tool="todo.write").get("harness_action") or {})
                  .get("shape") or ""))
check("A5 the todo.replan shape names note",
      "note" in ((diag.tools_report(tool="todo.replan").get("harness_action") or {})
                 .get("shape") or ""))

# ---- A6. an alias canonicalises to the real action ------------------------
_alias = diag.tools_report(tool="update_todos")
check("A6 the `update_todos` alias canonicalises to todo.update",
      (_alias.get("harness_action") or {}).get("name") == "todo.update", _alias)

# ---- B. no regression on real tools / truly unknown names -----------------
_real = diag.tools_report(tool="fs.read")
check("B1 a real tool keeps its normal answer",
      _real.get("ok") is True and "tool" in _real and "harness_action" not in _real,
      _real)
check("B2 a REAL tool is not mistaken for a harness action",
      _real.get("tool", {}).get("name") == "fs.read")
_unk = diag.tools_report(tool="nope.fake")
check("B3 a genuinely unknown name still answers 'unknown tool'",
      _unk.get("ok") is False and "unknown tool" in str(_unk.get("error")), _unk)

# ---- C. the hint is actionable -------------------------------------------
_hint = str(_r.get("hint") or "")
check("C1 the hint says the payload is TOP-LEVEL JSON",
      "top-level" in _hint.lower(), _hint)
check("C2 the hint names the exact action to emit", "todo.update" in _hint, _hint)

# ---- D. the dead native-priority entries are gone ------------------------
check("D1 _NATIVE_PRIORITY no longer lists a todo action",
      not [n for n in REG._NATIVE_PRIORITY if n.startswith("todo")],
      [n for n in REG._NATIVE_PRIORITY if n.startswith("todo")])
_offered = [t["function"]["name"] for t in REG.openai_tools(limit=None)]
check("D2 openai_tools does not offer a todo action",
      not [n for n in _offered if n.startswith("todo")],
      [n for n in _offered if n.startswith("todo")])
check("D3 openai_tools still offers the real high-frequency tools",
      "fs__read" in _offered and "shell__exec" in _offered, _offered[:12])

# ---- E. the route still works --------------------------------------------
check("E1 HARNESS_ACTION_NAMES still holds the three plan actions",
      all(n in A.HARNESS_ACTION_NAMES
          for n in ("todo.write", "todo.update", "todo.replan")))
_norm = A.normalize_action({"action": "tool", "tool": "todo.update",
                             "args": {"steps": [{"id": "n1", "status": "doing"}]}})
check("E2 a native todo.update call is coerced to the plan action",
      _norm.get("action") == "todo.update"
      and _norm.get("steps") == [{"id": "n1", "status": "doing"}], _norm)
_norm2 = A.normalize_action({"action": "tool", "tool": "fs.read",
                              "args": {"path": "x"}})
check("E3 a real tool call is NOT coerced",
      _norm2.get("action") == "tool" and _norm2.get("tool") == "fs.read", _norm2)

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
