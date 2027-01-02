#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (every tool.call card carries the round narration say across batch and harness actions) — pins wording/structure/call-shape in agent, core; drift reddens it with the behaviour intact
"""dcd48af41965 — every tool.call card carries the round narration say across batch and harness actions

WHY: measured 2026-12-14 in a live turn (session efaf664e5321): the model wrote
a prose sentence before every round, but only 1/14 cards carried `say`. The
single-call path attached `_round_say` to its card; the batch path
(`_apply_chat_batch`/`_one_tool`) and every harness-action path
(todo.write/update/replan, subagent, goal) never received it, so batched calls
and harness cards rendered with no narration. Telegram's relay_tool also
dropped `say` from the card text it forwards.

Fix: each of the six chat executors takes a keyword `say` and attaches
`say=(say or None)` to its `tool.call` event and its `persist_tool_card` record
(mirroring the single-call path); the turn loop passes `say=(_round_say or
None)` at all eight callsites; Telegram prepends the narration line to the
relayed card.

Run: python3 tests/acceptance/dcd48af41965_every_tool_call_card_carries_the_round_narration_say_across_batch_and_harness_actions.py
"""
import ast
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


AGENT = os.path.join(REPO, "src", "longrun", "agent", "agent.py")
tree = ast.parse(open(AGENT, encoding="utf-8").read())


def _calls(node, name):
    """All Call nodes under `node` whose callee's final attr/name == `name`."""
    for sub in ast.walk(node):
        if isinstance(sub, ast.Call):
            f = sub.func
            if (isinstance(f, ast.Name) and f.id == name) or \
               (isinstance(f, ast.Attribute) and f.attr == name):
                yield sub


def _first_arg_is(call, text):
    return (call.args and isinstance(call.args[0], ast.Constant)
            and call.args[0].value == text)


def _has_kw(call, kw):
    return any(k.arg == kw for k in call.keywords)


# --- A. every on_event("tool.call") emission carries say= --------------------
tool_calls = [c for c in _calls(tree, "on_event") if _first_arg_is(c, "tool.call")]
check("A1 tool.call emissions found", len(tool_calls) >= 8, str(len(tool_calls)))
missing = [c.lineno for c in tool_calls if not _has_kw(c, "say")]
check("A2 every tool.call emission carries say=", not missing,
      "missing at lines: %s" % missing)

# --- B. every persist_tool_card in the six executors carries say= ------------
EXECUTORS = {"apply_chat_todos", "_apply_chat_todo_updates", "_apply_chat_replan",
             "_apply_chat_subagent", "_apply_chat_goal_action", "_apply_chat_batch"}
persists = []
for fn in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]:
    if fn.name in EXECUTORS:
        persists.extend(_calls(fn, "persist_tool_card"))
check("B1 executor persists found", len(persists) >= 12, str(len(persists)))
missing_p = [c.lineno for c in persists if not _has_kw(c, "say")]
check("B2 every executor persist carries say=", not missing_p,
      "missing at lines: %s" % missing_p)

# --- C. the turn loop passes the round narration at every callsite -----------
callsites = [c for c in _calls(tree, "apply_chat_todos")] + \
            [c for c in _calls(tree, "_apply_chat_todo_updates")] + \
            [c for c in _calls(tree, "_apply_chat_replan")] + \
            [c for c in _calls(tree, "_apply_chat_subagent")] + \
            [c for c in _calls(tree, "_apply_chat_goal_action")] + \
            [c for c in _calls(tree, "_apply_chat_batch")]
check("C1 callsites found", len(callsites) == 8, str(len(callsites)))
missing_c = [c.lineno for c in callsites if not _has_kw(c, "say")]
check("C2 every callsite passes say=", not missing_c,
      "missing at lines: %s" % missing_c)

# --- D. Telegram shows the narration on the relayed card --------------------
chan = open(os.path.join(REPO, "src", "longrun", "core", "telegram", "channel.py"),
            encoding="utf-8").read()
check("D1 relay_tool renders say", 'event.get("say")' in chan)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
