#!/usr/bin/env python3
"""0d009a4e35ef — a malformed tool `args` never kills the turn; it reaches the gate as missing arguments

WHY (measured 2026-12-08, session `architect`, TWICE): the model emitted
`{"action":"tool","tool":"shell.exec","args":["…"]}` and
`dict(act.get("args") or {})` raised
`ValueError: dictionary update sequence element #0 has length 1; 2 is required`.
The exception escaped `_chat_tool_call`, killed a 52-round / 11-minute turn, and
the failure path reported it as "The model request failed. Review its provider
and model settings" — a MALFORMED CALL, blamed on the provider. (The second
occurrence was caught only because the new `turn.failure` event recorded the
traceback, which is how this site was found.)

This pins:
  A) `textkit.action_args` coerces every shape the model has been seen to emit:
     a dict passes, a JSON object STRING decodes, a LIST contributes its real
     `(k, v)` pairs only, everything else is `{}` — and it NEVER raises;
  B) the executed call sites behave that way: `agent._chat_tool_call` returns a
     normal (tool, {}) instead of raising, so the tool gate answers with its
     usual "missing required argument" nudge and the turn continues;
  C) `normalize_action` on a harness action with a malformed `args` also survives.

Deterministic: pure functions + the real registry, no server, no model, no network.

Run: python3 tests/acceptance/0d009a4e35ef_a_malformed_tool_args_never_kills_the_turn_it_reaches_the_gate_as_missing_arguments.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
TMP = tempfile.mkdtemp(prefix="sf-0d009a4-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.makedirs(os.environ["LONGRUN_DATA_DIR"], exist_ok=True)
sys.path.insert(0, SRC)

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:400]) if detail and not ok else ""))


# ---------------------------------------------------------------------------
# A. the pure coercer
# ---------------------------------------------------------------------------
from longrun.util.textkit import action_args  # noqa: E402

check("A1 a dict passes through (copied, so the caller can add keys)",
      action_args({"path": "a"}) == {"path": "a"})
check("A2 the exact crash shape (a list of bare strings) becomes {}",
      action_args(["battery"]) == {} and action_args(["a", "b"]) == {})
check("A3 a list of real pairs keeps them and drops the rest",
      action_args([["a", 1], ["b", 2], "x", ["short"]]) == {"a": 1, "b": 2},
      action_args([["a", 1], ["b", 2], "x", ["short"]]))
check("A4 a JSON OBJECT string is decoded (weak models emit the blob as a string)",
      action_args('{"command": "ls"}') == {"command": "ls"})
check("A5 a non-object string / None / number / bool become {} (never raises)",
      all(action_args(v) == {} for v in ("nope", "", None, 5, True, 3.5, b"x")),
      [action_args(v) for v in ("nope", "", None, 5, True, 3.5, b"x")])

# ---------------------------------------------------------------------------
# B. the executed path: the tool gate gets missing arguments, not an exception
# ---------------------------------------------------------------------------
from longrun.core import api_v02  # noqa: E402
from longrun.agent import agent as A  # noqa: E402

try:
    tc = A._chat_tool_call({"action": "tool", "tool": "fs.read",
                            "args": ["HELLO.txt"]}, api_v02)
    ok_b = tc is not None and tc[0] == "fs.read" and tc[1] == {}
    err_b = ""
except Exception as exc:  # noqa: BLE001 — the crash is the defect
    ok_b, err_b, tc = False, "%s: %s" % (type(exc).__name__, exc), None
check("B1 _chat_tool_call survives the exact shape that used to raise", ok_b,
      (tc, err_b))
try:
    tc2 = A._chat_tool_call({"action": "tool", "tool": "fs.read",
                             "args": [["path", "HELLO.txt"]]}, api_v02)
    ok_b2 = tc2 is not None and tc2[0] == "fs.read" and tc2[1].get("path") == "HELLO.txt"
    err_b2 = ""
except Exception as exc:  # noqa: BLE001
    ok_b2, err_b2, tc2 = False, "%s: %s" % (type(exc).__name__, exc), None
check("B2 a pair list still reaches the tool with its real argument",
      ok_b2, (tc2, err_b2))
check("B3 a normal dict call is untouched",
      A._chat_tool_call({"action": "tool", "tool": "fs.read",
                         "args": {"path": "HELLO.txt"}}, api_v02)
      == ("fs.read", {"path": "HELLO.txt"}))

# ---------------------------------------------------------------------------
# C. normalize_action (the parser every reply goes through) also survives
# ---------------------------------------------------------------------------
try:
    norm = A.normalize_action({"action": "todo__write", "args": ["battery"]})
    ok_c = isinstance(norm, dict) and norm.get("action") == "todo.write"
    err_c = ""
except Exception as exc:  # noqa: BLE001
    ok_c, err_c, norm = False, "%s: %s" % (type(exc).__name__, exc), None
check("C1 a harness action with malformed args stays a valid todo.write", ok_c,
      (norm, err_c))

print("\n---")
print("0d009a4e35ef: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
