#!/usr/bin/env python3
"""Provider tool call IDs survive native translation, normalization and events.

WHY (Dec-2026 frontier, OpenAI Agents SDK 0.27.0 [w31][w33]): tracing/realtime
events now carry the function tool call ID so concurrent calls can be joined
start-to-result. Longrun already captured `id` in rllm._acc_tool_calls but
_native_calls_action dropped it, so tool.call/tool.result could only join via
the local event id, never the provider's.

Contract:
  A _native_calls_action carries _call_id (single and batch)
  B normalize_action preserves _call_id (tool + harness-envelope branches)
  C a call without a provider id gains none (no synthesis)
  D the single and batch tool.call sites pass call_id from the action

Run: python3 tests/acceptance/63a17d5b19ea_native_tool_call_id_survives_into_trace.py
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


# A: single + batch carry the provider id
_text = rllm._native_calls_action({0: {"id": "call_abc123", "name": "fs__read",
                                       "arguments": "{\"path\": \"x.py\"}"}})
_act = json.loads(_text)
check("A1 single native call carries _call_id",
      _act.get("_call_id") == "call_abc123", _act)
_batch = json.loads(rllm._native_calls_action({
    0: {"id": "call_1", "name": "fs__read", "arguments": "{}"},
    1: {"id": "call_2", "name": "fs__write", "arguments": "{}"}}))
check("A2 batch items each carry their own _call_id",
      [c.get("_call_id") for c in _batch.get("calls") or []] == ["call_1", "call_2"],
      _batch)

# B: normalization preserves it
_norm = A.normalize_action(_act)
check("B1 normalize_action keeps _call_id on a tool call",
      _norm.get("_call_id") == "call_abc123", _norm)
_harness = A.normalize_action({"action": "tool", "tool": "todo.update",
                               "args": {"steps": []}, "_native": True,
                               "_call_id": "call_h1"})
check("B2 harness-envelope branch keeps _call_id",
      _harness.get("_call_id") == "call_h1", _harness)

# C: no provider id -> no synthesized id
_noid = json.loads(rllm._native_calls_action(
    {0: {"name": "fs__read", "arguments": "{}"}}))
check("C1 a call without a provider id gains no _call_id",
      "_call_id" not in _noid, _noid)

# D: event sites pass call_id through (source contract, both lanes)
_src = open(os.path.join(REPO, "src/longrun/agent/agent.py"), encoding="utf-8").read()
check("D1 tool.call sites pass call_id from the action",
      _src.count("call_id=") >= 2 and "_call_id" in _src, _src.count("call_id="))

print("---")
passed = sum(RESULTS)
print("%d/%d PASS" % (passed, len(RESULTS)))
sys.exit(0 if passed == len(RESULTS) else 1)
