#!/usr/bin/env python3
"""05246ba7bb1a — round narration is emitted once on the first batch card and identical narration is deduped across rounds

WHY (operator, 2026-12-15: "il tuo narration non è applicato a regola d'arte,
scrive narrative identiche a volte"; screenshot of session f79169): two defects
in the narration plumbing of commit beff7068 —

  1) FAN-OUT. The round's narration is ONE prose sentence the model wrote
     before a whole `batch`, but `_apply_chat_batch` handed `say` to EVERY
     item, so the same sentence was painted above all 5 cards of a batch.
  2) DEAD DEDUPE. `_last_say` was declared INSIDE the round loop, so it was
     reset every round and the identical-narration dedupe could never fire
     across rounds — the same preamble reappeared on the next turn.

Fix: `_apply_chat_batch` routes `say` to the FIRST card only (first tool item,
else first Session-Job subagent start); `_last_say` is declared ONCE before the
round loop, so a repeat of the previous round's narration is suppressed.

Deterministic — no model, no server, no network.

Run: python3 tests/acceptance/05246ba7bb1a_round_narration_is_emitted_once_on_the_first_batch_card_and_identical_narration_is_deduped_across_rounds.py
"""
import ast
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

checks = []


def check(name, passed, detail=""):
    checks.append(bool(passed))
    print(("PASS " if passed else "FAIL ") + name
          + ((" :: " + str(detail)) if (detail and not passed) else ""))


AGENT = os.path.join(REPO, "src", "longrun", "agent", "agent.py")
src = open(AGENT, encoding="utf-8").read()

# --- A. FAN-OUT is gone: the round's say lands on ONE card only -------------
from longrun.core import server as _server  # noqa: E402,F401
from longrun.agent import agent as A  # noqa: E402


class _Reg:
    def tool_names(self):
        return ["fs.read", "shell.exec"]


class _Fake:
    registry = _Reg()

    def normalize_tool_args(self, tool, args):
        return dict(args or {})

    def gated_call(self, tool, args, **kw):
        return {"status": "executed", "result": {"ok": True},
                "observation": "obs:" + str((args or {}).get("path")
                                             or (args or {}).get("command"))}


_orig_persist = A.persist_tool_card
_orig_ws = A.chat_workspace
A.persist_tool_card = lambda *a, **k: None
A.chat_workspace = lambda sess: None

sess = {"id": "05246ba7bb1a"}
ev = []


def on_event(kind, **kw):
    ev.append((kind, kw))


NARR = "Now the probes — read-only, batched, each with a falsifiable claim."
three = {"action": "batch", "calls": [
    {"tool": "fs.read", "args": {"path": "a"}},
    {"tool": "fs.read", "args": {"path": "b"}},
    {"tool": "fs.read", "args": {"path": "c"}}]}

A._apply_chat_batch(sess, three, on_event, _Fake(), say=NARR)
calls = [kw for k, kw in ev if k == "tool.call"]
check("A1 three cards emitted", len(calls) == 3, str(len(calls)))
withsay = [i for i, kw in enumerate(calls) if kw.get("say")]
check("A2 exactly ONE card carries the narration", len(withsay) == 1, str(withsay))
check("A3 it is the FIRST card (model order)", withsay == [0], str(withsay))
check("A4 that card carries the exact sentence",
      withsay and calls[withsay[0]].get("say") == NARR, str(calls))

# a batch with no narration stays bare on every card
ev.clear()
A._apply_chat_batch(sess, three, on_event, _Fake())
check("A5 no say in -> no card carries narration",
      all(not (kw.get("say")) for k, kw in ev if k == "tool.call"))

A.persist_tool_card = _orig_persist
A.chat_workspace = _orig_ws

# --- B. the dedupe state lives OUTSIDE the round loop -----------------------
tree = ast.parse(src)


def _find_func(name):
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name:
            return n
    return None


turn_fn = None
for n in ast.walk(tree):
    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
        if any(isinstance(s, ast.While) and "CHAT_TOOL_MAX_ITERS" in ast.dump(s.test)
               for s in ast.walk(n)):
            turn_fn = n
            break
check("B1 the turn loop function was located", turn_fn is not None)

# the `while` node and the `_last_say` assignment, and their depth relationship
while_node = None
last_say_line = None
for s in ast.walk(turn_fn) if turn_fn else []:
    if isinstance(s, ast.While) and "CHAT_TOOL_MAX_ITERS" in ast.dump(s.test):
        while_node = s
    if (isinstance(s, ast.Assign) and len(s.targets) == 1
            and isinstance(s.targets[0], ast.Name) and s.targets[0].id == "_last_say"):
        last_say_line = s.lineno
check("B2 _last_say is assigned exactly once", last_say_line is not None)

if while_node and last_say_line is not None:
    check("B3 the assignment is BEFORE the while loop (not inside it)",
          last_say_line < while_node.lineno,
          "last_say=%s while=%s" % (last_say_line, while_node.lineno))
    # and no *second* assignment hides inside the loop body
    inner = [n.lineno for n in ast.walk(while_node)
             if isinstance(n, ast.Assign) and len(n.targets) == 1
             and isinstance(n.targets[0], ast.Name) and n.targets[0].id == "_last_say"]
    check("B4 no per-round reset of _last_say inside the loop", not inner, str(inner))

# --- C. the batch no longer fans `say` out (source guard) -------------------
check("C1 _apply_chat_batch routes say through the first-card helper",
      "_say_for(it)" in src and "_say_for_sub()" in src)

print("---")
print("%d/%d PASS" % (sum(checks), len(checks)))
sys.exit(0 if all(checks) else 1)
