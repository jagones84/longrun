#!/usr/bin/env python3
"""c4a0d41c9be5 — an invalid action names the tool whose ARGUMENTS you sent.

Measured 2026-12-06 (session `architect`, **24 `retry` injections**): the model
repeatedly emitted a tool's arguments as a bare object —

    {"path": "…/config/tools.yaml", "start_line": 803, "end_line": 818}
    {"path": "…/evolution.py", "edits": [{"search": …, "replace": …}]}

— and every one got the generic "That was not a valid action … Emit either
{…}" plus a five-line registry tutorial. The model lost one full round per
attempt, and the tutorial is repeated 24 times even though the system prompt
already carries the discovery route. Worse, the stuck-call nudge suggested
reading "skills" named after tool sequences
(`fs.write-shell.exec-fs.write-shell.exec`), which is noise.

Contract:
  A a bare argument object names the ONE tool it belongs to and the exact
    envelope to wrap it in (fs.edit, fs.read), without the generic tutorial
  B an unknown tool name keeps the near-miss list AND the registry paragraph
  C the '"action":"tool" names no tool' mistake keeps its own hint
  D skill hints never surface a tool-sequence skill (a dotted name)
  E the stuck/repeat notes stay readable and keep their actionable steps

Deterministic and offline: the registry is the shipped config.
Run: python3 tests/acceptance/c4a0d41c9be5_invalid_action_names_the_tool.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="v1694-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
for d in ("cfg", "data"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import agent as A  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:400]) if detail and not ok else ""))


EDIT_ARGS = {"path": "/tmp/x.py", "edits": [{"search": "a", "replace": "b"}]}
READ_ARGS = {"path": "/tmp/x.py", "start_line": 1, "end_line": 55}
TUTORIAL = "Do not guess a name or an argument"

# ---- A) a bare argument object names its tool -------------------------------
_edit = A._invalid_action_note(EDIT_ARGS)
check("A1 the fs.edit argument shape names fs.edit and the envelope",
      "ARGUMENTS of `fs.edit`" in _edit
      and '{"action":"tool","tool":"fs.edit","args":<that object>}' in _edit,
      _edit[:400])
check("A2 the generic registry tutorial is NOT repeated when the tool is known",
      TUTORIAL not in _edit, _edit[:400])
_read = A._invalid_action_note(READ_ARGS)
check("A3 the fs.read argument shape names fs.read",
      "ARGUMENTS of `fs.read`" in _read, _read[:300])

# ---- B) an unknown tool keeps the discovery route --------------------------
_bad = A._invalid_action_note({"action": "tool", "tool": "web"})
check("B1 an unknown tool still gets near-misses",
      "Did you mean" in _bad, _bad[:300])
check("B2 and the registry paragraph (the tool is NOT identified)",
      TUTORIAL in _bad, _bad[:400])

# ---- C) the named mistake keeps its own hint -------------------------------
_named = A._invalid_action_note({"action": "tool", "shell": "x"})
check("C1 'action:tool' with no tool name keeps its exact correction",
      "names no tool" in _named and '"tool"' in _named, _named[:400])

# ---- D) no tool-sequence skill in a nudge ----------------------------------
_hints = A._skill_hints("fs.write shell.exec fs.read command failed")
check("D1 a tool-sequence skill name never becomes a hint",
      all("." not in h for h in _hints), _hints)
check("D2 the filter still returns real skills for a real topic",
      isinstance(_hints, list))

# ---- E) the stuck / repeat notes stay actionable ---------------------------
_rep = A._repeat_block_note("shell.exec", "missing REQUIRED argument(s) 'command'", 1,
                            _hints)
check("E1 the repeat note keeps its three ways out",
      "CALL BLOCKED" in _rep and "DIFFERENT command" in _rep
      and "ASK" not in _rep and "answer the user with ONE precise question" in _rep,
      _rep[:400])
check("E2 it does not advertise a dotted tool-sequence skill",
      "fs.write-shell.exec" not in _rep, _rep[:400])
_stuck = A._stuck_note("shell.exec", "exit=1", 2, 1, _hints)
check("E3 the stuck note keeps its questions and names only real skills",
      "YOU ARE STUCK" in _stuck and "fs.write-shell.exec" not in _stuck, _stuck[:400])

# ---- F) a hallucinated name is read through its ARGS, not its spelling ------
# Measured 2026-12-08 (operator screenshot, session `architect`): the model read the
# envelope's own `"tool"` KEY as a namespace and sent "tool__write" with a file's
# {"path","content"} — exactly `fs.write`'s inputs. The note answered
# "Did you mean: todo.write ?", a harness action that accepts neither key, so the
# model burned four rounds (tool, tool__write, tool__get, tool__todo_update) on one file.
_WRITE = {"action": "tool", "tool": "tool__write",
          "args": {"path": "tests/acceptance/x.py", "content": "#!/usr/bin/env python3\n"}}
_w = A._invalid_action_note(_WRITE)
check("F1 the args name the tool the model meant (fs.write), not a spelling neighbour",
      "`fs.write`" in _w and "Did you mean" not in _w, _w[:400])
check("F2 the note says WHY the name was wrong: `tool` is the envelope KEY",
      "ENVELOPE KEY" in _w, _w[:400])
_g = A._invalid_action_note({"action": "tool", "tool": "tool__get",
                             "args": {"agent": "A82"}})
check("F3 the same reading works for another namespace (agent.get)",
      "`agent.get`" in _g and "Did you mean" not in _g, _g[:400])
_none = A._invalid_action_note({"action": "tool", "tool": "flurble",
                                "args": {"zzz": 1}})
check("F4 no tool is invented when neither the name nor the args decide one",
      "Your args are" not in _none and "Did you mean" not in _none, _none[:400])
check("F5 the discovery route is still offered there",
      TUTORIAL in _none, _none[:400])

print("---")
passed = sum(RESULTS)
print("%d/%d PASS" % (passed, len(RESULTS)))
sys.exit(0 if passed == len(RESULTS) else 1)
