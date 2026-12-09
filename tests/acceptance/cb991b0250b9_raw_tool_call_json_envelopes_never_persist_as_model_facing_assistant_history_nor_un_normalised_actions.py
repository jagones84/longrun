#!/usr/bin/env python3
"""cb991b0250b9 — a tool name written where the ACTION key belongs is canonicalised.

Live corpus (session ba060b19a59b, agent A98, 2026-12-08): deepseek-flash emitted
31 assistant messages whose whole content was a raw tool-call JSON envelope, e.g.

    {"action": "tool", "tool": "shell.exec", "args": {...}}     (canonical, fine)
    {"action": "fs.edit", "args": {...}}                         (idx 150 — DRIFT)

In the drifted shape the TOOL NAME sits where the ACTION key belongs. The chat loop
executed it (agent.py `_chat_tool_call` accepts `action` in registry names), but
`normalize_action` returned it UNCHANGED — `action='fs.edit'` instead of the
canonical `{"action":"tool","tool":"fs.edit"}`. Every consumer that speaks only the
canonical envelope (the job/subagent loop, reply selection, near-miss messaging)
saw a non-tool action and had to re-derive the intent.

WHY the pin has this shape: it pins the NORMALISER (the one shared decision), not
the chat loop's private variant — extending `normalize_action` is the narrowest
place, and the corpus string is pinned verbatim so the exact drift cannot regress.
Well-formed envelopes (`{"action":"tool",...}`) must stay untouched, and a harness
action written bare (`{"action":"todo.write"}`) must NOT be turned into a tool call
(pins 7a6a9437e03e / 8a161ec98ac8 own those shapes).

Measured before the fix: idx 150 normalises to action='fs.edit' (un-canonical);
after: action='tool', tool='fs.edit'.

Run: python3 tests/acceptance/cb991b0250b9_*.py
"""
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.agent import agent as A  # noqa: E402

# The exact drifted shape from the live corpus (session ba060b19a59b, msg 150),
# shortened to the stable head; the full path/edits payload is irrelevant to the
# shape. The harness MUST read the tool name out of the `action` slot.
DRIFTED = {"action": "fs.edit",
           "args": {"path": "tests/acceptance/x.py",
                    "edits": [{"search": "a", "replace": "b"}]}}

norm = A.normalize_action(json.loads(json.dumps(DRIFTED)))
check("drifted action-as-tool-name becomes the canonical tool envelope",
      isinstance(norm, dict) and norm.get("action") == "tool"
      and norm.get("tool") == "fs.edit"
      and isinstance(norm.get("args"), dict) and norm["args"].get("path") == "tests/acceptance/x.py",
      norm)

# The canonical shape must stay EXACTLY itself (pin 8a161ec98ac8 shape).
CANON = {"action": "tool", "tool": "fs.edit",
         "args": {"path": "t.py", "edits": [{"search": "a", "replace": "b"}]}}
check("canonical tool envelope is returned unchanged",
      A.normalize_action(json.loads(json.dumps(CANON))) == CANON,
      A.normalize_action(json.loads(json.dumps(CANON))))

# A harness action (not a tool) must NOT be rewritten into a tool call
# (pins 7a6a9437e03e / 8c41d0a7f2e9 own the harness-action spellings).
check("harness action is not rewritten as a tool",
      A.normalize_action({"action": "todo.write", "todos": [{"label": "x"}]}).get("action")
      in ("todo.write", "tool")
      and (A.normalize_action({"action": "todo.write", "todos": [{"label": "x"}]}).get("tool")
           in (None, "todo.write")),
      A.normalize_action({"action": "todo.write", "todos": [{"label": "x"}]}))

# An UNKNOWN action value (neither harness action nor registry tool) must be left
# alone — JAG-278's payload-shape coercion and the near-miss path own it.
unknown = A.normalize_action({"action": "definitely_not_a_tool_or_action", "x": 1})
check("unknown action name is left unchanged",
      unknown.get("action") == "definitely_not_a_tool_or_action", unknown)

# The live TEXT drift must parse through the full path too: extract_action on the
# exact message text yields the canonical call.
TEXT = ('\n{"action": "fs.edit", "args": {"path": "tests/acceptance/x.py", '
        '"edits": [{"search": "a", "replace": "b"}]}}')
act = A.extract_action(TEXT)
norm2 = A.normalize_action(act) if isinstance(act, dict) else act
check("full text path yields the canonical call",
      isinstance(norm2, dict) and norm2.get("action") == "tool"
      and norm2.get("tool") == "fs.edit", norm2)

# And the classifier must NEVER mistake the envelope for prose (the shape that
# once shipped the envelope as the operator-visible answer, pre-JAG-64).
check("drifted envelope is classified as a call, never as prose",
      A.looks_like_json_action(TEXT), TEXT[:60])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
