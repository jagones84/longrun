#!/usr/bin/env python3
"""40da1b5281d1 — a JSON action wrapped in the bare `<tool_call>…</tool_call>` envelope is parsed.

Measured 2026-12-01 (session c712b83b0f68): DeepSeek/glm wrap the call in the
`<tool_call>` envelope with NO `<function=>` and NO `<arg_key>` inside. The old
parser owned the `<arg_key>/<arg_value>` dialect (c9e9d08b20a8) and the `<function=>` form
(v…), but a bare `<tool_call>{json}</tool_call>` fell through all of them: it was
not extracted as an action, was stored and shown as the model's final ANSWER, then
rejected as illegal ("your final answer was REJECTED … TASK LIST still has 3 open
step(s)") — the call was dropped and the turn looped on todo closure.

Deterministic, no live model, no network, no server.
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1447-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_EDITS_DIR"] = os.path.join(TMP, "edits")
os.environ["LONGRUN_RUNS_DIR"] = os.path.join(TMP, "runs")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_PROJECTS_DIR"] = os.path.join(TMP, "projects")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server                # noqa: E402,F401 — breaks the import cycle
from longrun.agent import agent                # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# The exact bytes from session c712b83b0f68 (msg 9).
READ = ('\n\n<tool_call>\n'
        '{"action":"tool","tool":"fs.read","args":{"path":"hello.txt"}}\n'
        '</tool_call>')
act = agent.extract_action(READ)
check("A1 the envelope resolves to a tool action",
      isinstance(act, dict) and act.get("action") == "tool", act)
check("A2 the tool name is read", (act or {}).get("tool") == "fs.read", act)
check("A3 the args are decoded, not left as text",
      isinstance((act or {}).get("args"), dict)
      and (act or {}).get("args", {}).get("path") == "hello.txt", act)
check("A4 the envelope is machine text, never chat prose",
      agent.looks_like_json_action(READ) is True)

# A harness action keeps its payload.
TODO = '<tool_call>{"action":"todo.update","id":"n3","status":"done"}</tool_call>'
act2 = agent.extract_action(TODO)
check("A5 a harness action in the envelope keeps its payload",
      isinstance(act2, dict) and act2.get("action") == "todo.update"
      and act2.get("status") == "done", act2)

# Prose then the envelope still yields the call.
PROSE = 'Let me read the file.\n' + READ.strip()
check("A6 prose + envelope still parses the call",
      (agent.extract_action(PROSE) or {}).get("tool") == "fs.read",
      agent.extract_action(PROSE))

# An empty envelope is not an action, and ordinary prose never matches.
check("A7 an empty envelope is not an action",
      agent.extract_action("<tool_call></tool_call>") is None)
check("A8 ordinary prose does not match",
      agent.extract_action("Sure, here is the answer.") is None
      and agent.looks_like_json_action("Sure, here is the answer.") is False)

# No regression: the `<arg_key>/<arg_value>` dialect (c9e9d08b20a8) still parses.
ARGKV = ('<tool_call>action</arg_key><arg_value>tool</arg_value>'
         '<arg_key>tool</arg_key><arg_value>fs.read</arg_value>'
         '<arg_key>args</arg_key><arg_value>{"path": "x.py"}</arg_value></tool_call>')
check("A9 the arg_key dialect still parses (no regression)",
      (agent.extract_action(ARGKV) or {}).get("tool") == "fs.read",
      agent.extract_action(ARGKV))

# No regression: the `<function=>` Hermes form still parses.
HERMES = ('<tool_call><function=fs.read>'
          '<parameter=path>y.py</parameter></function></tool_call>')
check("A10 the <function=> form still parses (no regression)",
      (agent.extract_action(HERMES) or {}).get("tool") == "fs.read",
      agent.extract_action(HERMES))

print("%d/%d checks" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
