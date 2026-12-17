#!/usr/bin/env python3
"""7c37098fc7f4 — coordinator reset-before-delegate rule in the prompt + agentcall pointer.

WHY: a coordinator delegating through `agentcall.launch` reused a stale
session's whole transcript (cost, and a wrong topic carried into the new task).
The rule must be in the system prompt a coordinator reads (the roster block in
`model.prompt`), and the `agentcall.launch` tool description must POINT to it
instead of restating the logic.

Run: python3 tests/acceptance/7c37098fc7f4_coordinator_reset_before_delegate_rule_in_system_prompt_and_agentcall_pointer.py
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
TMP = tempfile.mkdtemp(prefix="sf-7c37-")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.model import prompt as P          # noqa: E402
from longrun.agent import agents as A          # noqa: E402
from longrun.tools.promoted import agentcall   # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


A.REGISTRY.designate("probe-root", name="probe-root")
A.REGISTRY.designate("probe-boss", name="probe-boss", reports_to="probe-root")
A.REGISTRY.designate("probe-leaf", name="probe-leaf", reports_to="probe-boss")

boss = P._provider_role({"id": "probe-boss"}, "/tmp", {})
leaf = P._provider_role({"id": "probe-leaf"}, "/tmp", {})

# ---- A) the rule is in the COORDINATOR prompt, not the leaf's --------------
check("A1 a coordinator's prompt carries the RESET BEFORE DELEGATE rule",
      "RESET BEFORE DELEGATE" in boss)
check("A2 the leaf prompt does not carry it",
      "RESET BEFORE DELEGATE" not in leaf)
block = next((ln for ln in boss.splitlines()
              if ln.startswith("RESET BEFORE DELEGATE")), "")
check("A3 the rule names agentcall.launch + sessions.reset",
      "agentcall.launch" in block and "sessions.reset" in block, block[:200])
check("A4 the rule names sessions.peek with the cheap-ledger caveat",
      "sessions.peek" in block and "never the full transcript" in block, block[:200])
check("A5 the rule offers the three choices reset / compact / nothing",
      "reset" in block and "compact" in block and "nothing" in block, block[:200])
check("A6 the rule keeps same-topic -> launch as-is",
      "same topic" in block.lower() and "as-is" in block, block[:200])
check("A7 the rule is ONE concise line (<=420 chars)",
      0 < len(block) <= 420, "len=%d" % len(block))

# ---- B) the agentcall.launch description POINTS at the rule ---------------
desc = ((agentcall.TOOL_SCHEMAS.get("agentcall.launch") or {}).get("description") or "")
check("B1 agentcall.launch description carries the pointer",
      "reset-before-delegate" in desc and "system prompt" in desc, desc[-200:])
check("B2 the pointer does NOT restate the logic",
      "sessions.peek" not in desc and "sessions.reset" not in desc, desc[-200:])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
