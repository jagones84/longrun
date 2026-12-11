#!/usr/bin/env python3
"""14312dc87f9e — team delegation is the `agentcall` TOOL; the harness action is RETIRED.

History: JAG-450 added a `dispatch` chat action that ran a real turn in a
teammate's own session (its ROLE, model and transcript), so an orchestrator could
distribute work across the org chart. 2026-12-12 (evo/retire-dispatch): that
action is entirely contained in `agentcall.launch` — detached job, `assigned_by`,
placeholder-aim refusal, subtree scope — so the harness executes NOTHING and
answers "dispatch is retired: use the `agentcall` tool". The old engine, the
detached job wrapper and the parallel groups are gone. These checks lock the NEW
contract.

Deterministic, no model, no network, no server.
Run: python3 tests/acceptance/14312dc87f9e_team_dispatch.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-14312-")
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


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


from longrun.core import server as _srv  # noqa: E402,F401 — first: breaks the agent<->server cycle
from longrun.agent import agent as A  # noqa: E402

AGENT = read("src", "longrun", "agent", "agent.py")
PROMPTS = read("src", "longrun", "agent", "prompts.py")
CARDS = read("webui", "assets", "app", "04-toolcards.js")

check("T1 the retired dispatch answers with the agentcall spelling",
      "dispatch is retired: use the `agentcall` tool" in AGENT)
check("T2 no delegation engine survives in the harness (no job created, no turn drained)",
      "JOBS.create" not in AGENT and "JOBS.dispatch" not in AGENT
      and "chat_stream_gen" not in AGENT)
check("T3 the team prompt teaches ONLY agentcall (no dispatch action spelling)",
      '{"action":"dispatch"' not in PROMPTS and "agentcall.launch" in PROMPTS)
check("T4 the prompt keeps the team rules (live roster, peek-before-reuse, never reset)",
      "NEVER `sessions.reset`" in PROMPTS and "`sessions.peek`" in PROMPTS
      and "`agentcall.launch` = teammate" in PROMPTS)
check("T5 the dispatcher stub answers retired and never raises",
      "def _apply_chat_dispatch" in AGENT and "def _dispatch_detached" in AGENT
      and "dispatch is retired" in AGENT.split("def _apply_chat_dispatch")[1][:900])
check("T6 an agentcall.launch card exists in the UI renderer",
      "agentcall.launch" in CARDS)

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
