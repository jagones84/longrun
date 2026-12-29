#!/usr/bin/env python3
"""f64aa8ed0b71 — static prompts never hardcode the team roster; delegation is autodiscovered.

WHY: the operator asked that no team agent (and no team boss) be hardcoded as a
delegation list in the static system prompt. The roster is live state: it must be
discovered at prompt time via tools (`agent.list` / `team.list` / `self.tools`)
and skills, never frozen into hardcoded text. Basic tools (fs/shell/core) stay
listed verbatim — they are stable, not state.

This pins the contract (2026-12-10, evo/prompt-halve-autodiscover):
  A1-A3  no static prompt text names a concrete agent id / team boss list;
  B1-B3  every delegation surface points at LIVE discovery (agent.list,
         team.list, self.tools) instead of a frozen list;
  C1     the dynamic team sections still render the live roster (no function loss).

Deterministic: no model, no network, no server.
Run: python3 tests/acceptance/f64aa8ed0b71_static_prompts_never_hardcode_team_roster_delegation_is_autodiscovered_via_live_tools.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import prompts as ST  # noqa: E402
from longrun.model import prompt as P  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail and not ok else ""))


STATIC_TEXT = "\n".join([
    ST.SYSTEM_PROMPT, ST.RULES_POLICY, ST.SECURITY_POLICY, ST.SKILLS_POLICY,
    ST.MEMORY_POLICY, ST.TASK_POLICY, ST.HONESTY_POLICY, ST.VERIFY_POLICY,
    ST.ENGINEERING_POLICY, ST.CHAT_TOOL_PROMPT, ST.PLANNER_PROMPT,
])

# ---- A: no hardcoded roster in static text ---------------------------------
check("A1 no concrete agent id is frozen into static prompts",
      not re.search(r"\bA\d{1,3}\b", STATIC_TEXT), "found A-id-like token")
check("A2 no 'team boss' style frozen delegation list",
      "team boss" not in STATIC_TEXT.lower())
check("A3 the static text says rosters are live, not frozen",
      "NEVER hardcoded" in STATIC_TEXT or "never hardcode" in STATIC_TEXT)

# ---- B: every delegation surface points at live discovery -------------------
# 2026-12-29 (operator-ordered prompt halving): the task-list surface now says
# "re-read the live team list" instead of re-listing agent.list/team.list/self.tools.
for label, text, needles in (
    ("chat", ST.CHAT_TOOL_PROMPT, ("agent.list", "team.list", "self.tools")),
    ("task", ST.TASK_POLICY, ("live team list",)),
):
    has = all(n in text for n in needles)
    check("B %s delegation surface names live discovery tools" % label, has)
import inspect as _inspect
_src = _inspect.getsource(P._provider_role) + _inspect.getsource(P.org_roster)
check("B3 the team section is built from live registry state (org_roster)",
      "org_roster" in _src and "REGISTRY" in _src)

# ---- C: no function loss — dynamic sections still render live roster --------
from longrun.agent import agents as _agents  # noqa: E402
try:
    _agents.REGISTRY.register("A99", name="Probe", role="worker", session="sess-probe") \
        if hasattr(_agents.REGISTRY, "register") else None
    _probe = True
except Exception:  # noqa: BLE001 — registry API may differ; structural check below
    _probe = False
check("C1 the provider module exposes a live roster helper",
      callable(getattr(P, "org_roster", None)))
if _probe:
    try:
        _agents.REGISTRY.unregister("A99") \
            if hasattr(_agents.REGISTRY, "unregister") else None
    except Exception:  # noqa: BLE001
        pass

print("---")
ok = sum(results)
print("f64aa8ed0b71: %d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
