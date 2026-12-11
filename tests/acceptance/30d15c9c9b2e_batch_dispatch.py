#!/usr/bin/env python3
"""30d15c9c9b2e — a dispatch item inside a batch is DETECTED and answered RETIRED, never run.

History: BATCH-BUG (live, A54 x2) — a dispatch inside `{"action":"batch","calls":[…]}` was
either dropped into the tool lane ("not a valid tool call") or the subagent lane (any
`goal` key), and the delegation died silently. 2026-12-12 (evo/retire-dispatch): the
harness runs no delegation at all, so the contract is now: EVERY spelling the model used
to reach a teammate (exact action, tool envelope, bare {address + payload}) stays in the
retired lane and is answered "use agentcall" — never a silent drop, never an SJ subjob
with a different target.

Deterministic, no model, no network, no server.
Run: python3 tests/acceptance/30d15c9c9b2e_batch_dispatch.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-30d15-")
for k, v in {
    "LONGRUN_AGENTS_FILE": os.path.join(TMP, "agents.json"),
    "LONGRUN_SESSIONS_DIR": os.path.join(TMP, "sessions"),
    "LONGRUN_DB": os.path.join(TMP, "events.db"),
    "LONGRUN_CONFIG_DIR": os.path.join(TMP, "cfg"),
    "LONGRUN_JOBS_FILE": os.path.join(TMP, "jobs.json"),
    "LONGRUN_TEAMS_FILE": os.path.join(TMP, "teams.json"),
}.items():
    os.environ[k] = v
os.makedirs(os.path.join(TMP, "sessions"), exist_ok=True)
os.makedirs(os.path.join(TMP, "cfg"), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


from longrun.core import server as _srv  # noqa: E402,F401 — first: breaks the agent<->server cycle
from longrun.agent import agent as A  # noqa: E402

check("T1 batch_items reads every envelope key, drops non-dicts",
      A.batch_items({"action": "batch", "calls": [{"action": "x"}, 42, "s"]}) == [{"action": "x"}]
      and A.batch_items({"tool_calls": [{"action": "y"}]}) == [{"action": "y"}]
      and A.batch_items({"batch": [{"action": "z"}]}) == [{"action": "z"}]
      and A.batch_items({"parallel": [{"action": "w"}]}) == [{"action": "w"}]
      and A.batch_items("nope") == [] and A.batch_items({}) == [], "")
check("T2 exact dispatch recognised (retired detector)",
      A._is_dispatch_item({"action": "dispatch", "agent": "A5", "aim": "do it"}), "")
check("T3 tool-envelope dispatch recognised (retired detector)",
      A._is_dispatch_item({"action": "tool", "tool": "dispatch",
                           "args": {"agent": "A5", "aim": "do it"}}), "")
check("T4 bare {agent, goal} recognised (never a silent SJ spawn)",
      A._is_dispatch_item({"agent": "A5", "goal": "do it"})
      and A._is_dispatch_item({"to": "A5", "detail": "do it"}), "")
check("T5 subagent and goal are never dispatch",
      not A._is_dispatch_item({"action": "subagent", "agent": "A5", "goal": "do it"})
      and not A._is_dispatch_item({"action": "goal", "agent": "A5", "goal": "do it"}), "")

_t, _s, _d = A._split_batch_items([
    {"action": "tool", "tool": "shell.exec", "args": {}},
    {"action": "dispatch", "agent": "A5", "aim": "x"},
    {"action": "subagent", "aim": "y"},
    {"agent": "A6", "aim": "z"},
])
check("T6 lanes split: 1 tool, 1 subagent(SJ), 2 retired dispatches",
      (len(_t), len(_s), len(_d)) == (1, 1, 2), (len(_t), len(_s), len(_d)))

# The batch lane answers each retired item, in model order, and runs no delegation.
_calls = []


def _ev(kind, **kw):
    _calls.append((kind, kw.get("tool")))


_obs = A._apply_chat_batch({"id": "s-batch"},
                           {"action": "batch", "calls": [
                               {"action": "dispatch", "agent": "A5", "aim": "x"}]},
                           _ev, None)
check("T7 a batched dispatch is answered retired (never silent, never a turn)",
      "dispatch is retired" in _obs and "agentcall" in _obs, _obs[:120])
check("T8 no subagent/spawn budget is touched by a retired item",
      "subagent" not in [t for _, t in _calls], str(_calls)[:200])

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
