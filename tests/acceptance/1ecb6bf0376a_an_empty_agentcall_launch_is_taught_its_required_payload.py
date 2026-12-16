#!/usr/bin/env python3
"""1ecb6bf0376a — an empty agentcall.launch is taught its required payload

WHY: operator screenshot (2026-12-16): `agentcall.launch` called with input "{}"
failed with exit=64 "missing REQUIRED argument(s) 'aim'" — a raw gate rejection.
The empty-call teaching path (`agent._empty_call_note`) exists exactly to turn
that into a retry that names the payload, but `_empty_required` reads only
`registry.TOOL_SCHEMAS`, where promoted tools do NOT live (agentcall.launch is
in `tools/promoted/agentcall.py`, exposed via `tool_spec`) — so it returned ()
and the call was dispatched to the gate instead of taught. Same root cause as
the 2026-12-13 todo.update fix (c5da04c31a01), one namespace over.

Run: python3 tests/acceptance/1ecb6bf0376a_an_empty_agentcall_launch_is_taught_its_required_payload.py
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


check("_empty_required knows agentcall.launch needs `aim`",
      A._empty_required("agentcall.launch") == (("aim", "string"),),
      A._empty_required("agentcall.launch"))
_note = A._empty_call_note("agentcall.launch", {}, None)
check("an empty agentcall.launch is taught, not dispatched",
      bool(_note) and "aim" in _note and "agentcall.launch" in _note, _note)
check("the teaching template names the required payload",
      '"aim": <string>' in A._empty_template("agentcall.launch"),
      A._empty_template("agentcall.launch"))
check("a non-empty agentcall.launch is untouched",
      A._empty_call_note("agentcall.launch", {"aim": "x"}, None) == "")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
