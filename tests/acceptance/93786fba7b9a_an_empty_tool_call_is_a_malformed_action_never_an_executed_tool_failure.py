#!/usr/bin/env python3
"""93786fba7b9a — an EMPTY tool call is a malformed ACTION, never an executed tool.

2026-12-08 (operator, screenshot: `python.run input {}` → "missing REQUIRED argument
'code'", "i cant see any tool call or err"): over 6,625 stored tool cards, 434
failed (6.6%). 62 were argument-contract rejections and 25 of those were calls that
arrived with NO payload at all — all on small/flash models. They were dispatched
anyway, failed the schema pre-dispatch and were painted as a red tool card plus
"Tool … FAILED — do not report it as done", which reads as a harness bug and costs a
full model round-trip. A call with no payload for a tool whose schema REQUIRES one
can never succeed, so it is a malformed action.

The native path could also MANUFACTURE that symptom and destroy the evidence:
  * a streamed fragment without `index` opened a NEW slot per fragment, so the name
    and its arguments landed in different slots → the tool ran with `{}`;
  * `arguments` sent as an OBJECT was `str()`-ed (Python repr) → json.loads failed;
  * a truncated/malformed blob was silently turned into `{}` ("the model sent
    nothing"), instead of being reported as malformed.

  A  an empty call for a tool with REQUIRED args is refused pre-dispatch and named
  B  a real call, a no-required tool and an unknown tool are NOT touched
  C  a malformed/truncated arguments blob is reported as MALFORMED, not "empty"
  D  native fragments without `index` accumulate into ONE call (args survive)
  E  native `arguments` as an object survive
  F  the malformed blob travels as `args_error` through normalize_action
  G  BOTH tool lanes gate BEFORE the tool.call card (no red card for a call that
     never ran)

Deterministic, offline: imports the parser/model helpers and calls them.
Run: python3 tests/acceptance/93786fba7b9a_...py
"""
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import agent as A            # noqa: E402
from longrun.model import rllm                  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# ---- A: the empty call is refused and named --------------------------------
_note = A._empty_call_note("python.run", {}, {"action": "tool",
                                               "tool": "python.run",
                                               "args": {}})
check("A1 an empty python.run is refused with the required argument named",
      "python.run" in _note and "`code` (string)" in _note, _note)
check("A2 the note says NOTHING was executed and shows the call shape",
      "NOTHING was executed" in _note
      and '{"action":"tool","tool":"python.run","args":{"code": <string>}}' in _note,
      _note)
check("A3 the shell.exec contract is named too",
      "`command` (string)" in A._empty_call_note("shell.exec", {}, None))

# ---- B: no over-reach -----------------------------------------------------
check("B1 a call WITH its payload is untouched",
      A._empty_call_note("python.run", {"code": "print(1)"}, None) == "")
check("B2 a tool with NO required arguments may be called empty",
      A._empty_call_note("self.tools", {}, None) == "")
check("B3 an unknown tool is left to dispatch (it owns the real reason)",
      A._empty_call_note("nope.unknown", {}, None) == "")

# ---- C: malformed is NOT the same as empty --------------------------------
_mal = A._empty_call_note("python.run", {},
                          {"action": "tool", "tool": "python.run", "args": {},
                           "args_error": '{"code": "print(1)'})
check("C1 a malformed/truncated blob is named as such",
      "MALFORMED/TRUNCATED" in _mal and '{"code": "print(1)' in _mal, _mal)
check("C2 it does not tell the model it sent nothing",
      "carried NO arguments" not in _mal, _mal)

# ---- D: the accumulator keeps a call whose fragments carry no `index` ------
_acc = {}
rllm._acc_tool_calls(_acc, [{"function": {"name": "python.run"}}])
rllm._acc_tool_calls(_acc, [{"function": {"arguments": '{"code": "print(1)"}'}}])
_synth = rllm._native_calls_action(_acc)
check("D1 name + arguments land in ONE slot", len(_acc) == 1, _acc)
try:
    _act = json.loads(_synth)
except ValueError:
    _act = {}
check("D2 the synthesised call still carries its code",
      _act.get("args", {}).get("code") == "print(1)", _synth)

# ---- E: `arguments` delivered as an OBJECT survive ------------------------
_acc2 = {}
rllm._acc_tool_calls(_acc2, [{"index": 0, "function": {
    "name": "python.run", "arguments": {"code": "print(2)"}}}])
check("E1 an object-shaped arguments payload is not lost",
      json.loads(rllm._native_calls_action(_acc2)).get("args", {}).get("code")
      == "print(2)")

# ---- F: a malformed blob keeps its evidence -------------------------------
_acc3 = {}
rllm._acc_tool_calls(_acc3, [{"index": 0, "function": {
    "name": "python.run", "arguments": '{"code": "print(3)'}}])
_synth3 = rllm._native_calls_action(_acc3)
_f3 = json.loads(_synth3)
check("F1 the malformed blob is carried as args_error",
      _f3.get("args_error") == '{"code": "print(3)' and _f3.get("args") == {}, _synth3)
_norm = A.normalize_action(_f3)
check("F2 normalize_action keeps args_error for the gate",
      _norm.get("args_error") == '{"code": "print(3)' and _norm.get("args") == {}, _norm)
check("F3 the gate uses it", "MALFORMED/TRUNCATED" in
      A._empty_call_note("python.run", _norm.get("args") or {}, _norm))

# ---- G: both lanes gate BEFORE the tool.call card -------------------------
_src = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
            encoding="utf-8").read()
_single_gate = _src.find("_empty_note = _empty_call_note(tool, args, act)")
_batch_gate = _src.find("_empty_note = _empty_call_note(tool, args, it)")
_batch_card = _src.find('_call_ev = on_event("tool.call"', 0)
_single_card = _src.find('_call_ev = on_event("tool.call"', _single_gate)
check("G1 the single-call gate is wired", _single_gate != -1)
check("G2 it runs BEFORE the tool.call card (a call that never ran paints none)",
      0 <= _single_gate < _single_card, (_single_gate, _single_card))
check("G3 the batch lane gates before ITS card too",
      0 <= _batch_gate < _batch_card, (_batch_gate, _batch_card))
check("G4 a top-level payload is still repaired, not gated",
      A._chat_tool_call({"action": "tool", "tool": "shell.exec", "command": "ls"},
                        type("X", (), {"registry": type("R", (), {
                            "tool_names": staticmethod(
                                lambda: {"shell.exec", "python.run", "self.tools"})}),
                            "normalize_tool_args": staticmethod(lambda t, a: a)})())
      == ("shell.exec", {"command": "ls"}))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
