#!/usr/bin/env python3
"""457403a3e369 — a retired dispatch item never touches the subagent spawn budget.

History: F1/F2 — a batch `dispatch` item (work for a teammate's session) was routed
into the Session-Job lane (a spawn, different semantics AND the subagent budget).
The splitter kept teammate work OUT of sub_items. 2026-12-12 (evo/retire-dispatch):
the harness runs no delegation, so the invariant is stronger — a dispatch item
lands in the retired lane, is answered "use agentcall", and the SJ scheduler is
never even called (the budget itself is pinned by 7d41d9ed1f89_subagent_run_budget).
Deterministic, no model, no network, no server.
Run: python3 tests/acceptance/457403a3e369_spawn_budget_dispatch.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-45740-")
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
from longrun.agent import session_jobs as SJ  # noqa: E402

_tool, _sub, _disp = A._split_batch_items([
    {"action": "dispatch", "agent": "A9", "goal": "do team"},
    {"action": "subagent", "aim": "own child"},
])
check("F2a a dispatch item (even with a goal) never lands in sub_items",
      len(_disp) == 1 and [s.get("aim") for s in _sub] == ["own child"],
      str((_tool, _sub, _disp)))

# F2c: the SJ scheduler must never be reached for a retired item — prove it with a
# patched create that records any call.
_seen = []
_orig_create = SJ.create


def _spy_create(*a, **k):
    _seen.append(1)
    return {"ok": False, "error": "spy"}


SJ.create = _spy_create
try:
    _obs = A._apply_chat_batch(
        {"id": "s-budget"}, {"action": "batch", "calls": [
            {"action": "dispatch", "agent": "A9", "goal": "do team"}]},
        lambda *a, **k: None, None)
finally:
    SJ.create = _orig_create

check("F2b the retired lane answers, it does not enqueue an SJ subjob",
      "dispatch is retired" in _obs, _obs[:120])
check("F2c the Session-Job scheduler is never called for a retired dispatch item",
      _seen == [], _seen)

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
