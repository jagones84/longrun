#!/usr/bin/env python3
"""e56c11a133f9 — the batch LANES: tool vs subagent(SJ) vs retired dispatch never mix.

A `batch` carries full-action dicts in calls/tool_calls/batch/parallel. Routing:
tool calls run as tools; `subagent` actions (or bare aim items) become ONE Session
Job (SJ) executed by the SJ scheduler; dispatch items — however spelled — land in
the RETIRED lane and are answered "use agentcall", because 2026-12-12
(evo/retire-dispatch) the harness runs no delegation. A retired item must NEVER
become an SJ subjob (different semantics, wrong target, subagent budget).
Deterministic, no network, no model, no server.
Run: python3 tests/acceptance/e56c11a133f9_batch_lanes.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-e56c1-")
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

_t, _s, _d = A._split_batch_items([
    {"action": "tool", "tool": "fs.read", "args": {"path": "x"}},
    {"action": "subagent", "aim": "child one"},
    {"action": "subagent", "aim": "child two"},
    {"action": "dispatch", "agent": "A5", "aim": "teammate one"},
    {"action": "tool", "tool": "dispatch", "args": {"to": "A6", "goal": "teammate two"}},
    {"agent": "A7", "aim": "teammate three (bare shape)"},
])
check("T2 lanes split: 1 tool, 2 SJ subs, 3 retired dispatches",
      (len(_t), len(_s), len(_d)) == (1, 2, 3), (len(_t), len(_s), len(_d)))
check("T3 every retired item is recognised as dispatch, and none is a subagent action",
      all(A._is_dispatch_item(it) for it in _d)
      and all(str(it.get("action") or "").lower() != "subagent" for it in _d), "")

_calls = []


def _ev(kind, **kw):
    _calls.append((kind, kw.get("tool")))


_obs = A._apply_chat_batch(
    {"id": "s-lanes"}, {"action": "batch", "calls": [
        {"action": "dispatch", "agent": "A5", "aim": "teammate one"}]}, _ev, None)
check("T4 the retired lane answers with the agentcall spelling",
      "dispatch is retired" in _obs, _obs[:120])
check("T5 no spawn/subagent event is emitted by a retired item",
      [t for _, t in _calls if t == "subagent"] == [], str(_calls)[:200])

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
