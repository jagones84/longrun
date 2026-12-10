#!/usr/bin/env python3
"""6f0a52c1d9e3 — a native empty call re-offers the schema the request never sent.

WHY (measured 2026-12-10, session `architect`, model
`openrouter:meta/muse-spark-1.3-contributor`): `llm.native_tools_max` sends only
the 23 CORE schemas (`_NATIVE_PRIORITY`). The model emitted a NATIVE call to
`git.note_add` — a catalogue tool OUTSIDE that list — eight times in a row with
`arguments={}`, while `self.tools` (advertised, so it HAD a schema) carried its
arguments in the same turn. The provider does not validate a native function
name, so the call reached the loop; with no schema in the request the model could
not fill it, and the old repeat retry ("it was spelled out above and is not
repeated") gave it nothing new. Same loop on `git.salvage` × 11.

Contract:
  A  a native call is MARKED `_native` and the marker survives normalize_action
  B  `_offer_native_schema` adds the missing tool's REAL schema (required args
     included) to the turn's native list — once, bounded, never for an off turn
  C  the first note NAMES the schema-exposure cause and keeps the exact template
  D  when it could not be offered, the note tells the model to use the TEXT lane
  E  an ordinary (non-native) empty call keeps the plain wording

Run: python3 tests/acceptance/6f0a52c1d9e3_a_native_empty_call_reoffers_the_schema_the_request_never_sent.py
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


# ---- A: the origin marker survives the text round-trip --------------------
_text = rllm._native_calls_action({0: {"name": "git__note_add",
                                       "arguments": ""}})
_act = json.loads(_text)
check("A1 a native call is marked `_native`", _act.get("_native") is True, _act)
_norm = A.normalize_action(_act)
check("A2 normalize_action keeps `_native`", _norm.get("_native") is True, _norm)
check("A2b a native call WITH args keeps them",
      _act.get("args") == {} and _norm.get("tool") == "git.note_add", _norm)

# ---- B: the missing schema is offered -------------------------------------
_added = set()
check("B1 no native list (native tools off) -> not offered",
      A._offer_native_schema("git.note_add", [], _added) is False)
_offered = [{"type": "function",
             "function": {"name": "self__tools", "parameters": {"type": "object"}}}]
_ok = A._offer_native_schema("git.note_add", _offered, _added)
check("B2 the schema is appended to the turn's native list", _ok is True, _offered)
_names = [t["function"]["name"] for t in _offered]
check("B3 it is the REAL schema, required args included",
      "git__note_add" in _names
      and set((_offered[_names.index("git__note_add")]["function"]["parameters"]
               or {}).get("required") or []) == {"target", "text"},
      _names)
check("B4 the same tool is never added twice",
      A._offer_native_schema("git.note_add", _offered, _added) is False
      and _names.count("git__note_add") == 1, _names)
_bound = set()
_list = [{"type": "function", "function": {"name": "self__tools"}}]
for _n in ("git.note_add", "git.salvage", "git.notes", "git.unmerged", "git.conflicts"):
    A._offer_native_schema(_n, _list, _bound, limit=2)
check("B5 the per-turn growth is bounded", len(_list) == 3, len(_list))

# ---- C: the note names the cause and keeps the template -------------------
_note = A._empty_call_note("git.note_add", {}, {"action": "tool",
                                                "tool": "git.note_add",
                                                "args": {}, "_native": True},
                           native_offered=True)
check("C1 the note names the schema-exposure cause",
      "NATIVE function call" in _note and "schema" in _note, _note[:200])
check("C2 it says the schema is available NOW",
      "native list now" in _note, _note[:250])
check("C3 the exact template is still there",
      '{"action":"tool","tool":"git.note_add","args":{"target": <string>, "text": <string>}}'
      in _note, _note)

# ---- D: un-offered native call -> the TEXT lane is named ------------------
_n2 = A._empty_call_note("git.note_add", {}, {"action": "tool",
                                              "tool": "git.note_add",
                                              "args": {}, "_native": True})
check("D1 the note says the function is not in the native list",
      "not in the request's native tool list" in _n2, _n2[:200])
check("D2 the note offers the JSON-as-TEXT fallback",
      "TEXT" in _n2, _n2[-220:])

# ---- E: ordinary empty calls keep the plain wording -----------------------
_n3 = A._empty_call_note("python.run", {}, None)
check("E1 a non-native empty call says 'carried NO arguments'",
      "carried NO arguments" in _n3 and "NATIVE" not in _n3, _n3[:160])
check("E2 the shape is unchanged for existing callers",
      '{"action":"tool","tool":"python.run","args":{"code": <string>}}' in _n3, _n3)

print("---")
passed = sum(RESULTS)
print("%d/%d PASS" % (passed, len(RESULTS)))
sys.exit(0 if passed == len(RESULTS) else 1)
