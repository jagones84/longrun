#!/usr/bin/env python3
"""3f66412bcc18 — parallelism and bounded waits are the agentcall/job engine, not dispatch.

History (A54 live findings): P1 dispatches to DIFFERENT teammates in one batch ran
concurrently (same teammate stayed sequential); P2 a dispatch never hung the
orchestrator forever (bounded, then "still running + where to read it"); P3 the
prompt said what to do on permission_denied. 2026-12-12 (evo/retire-dispatch):
concurrency is `agentcall.launch agents:[...]` (ONE job, N workers) plus job
deployment waves; the bounded wait is `job.wait` / `agentcall.wait`. The harness
keeps NO per-teammate dispatch groups (the retired helper returns None).
Deterministic, no model, no network, no server.
Run: python3 tests/acceptance/3f66412bcc18_parallel_dispatch.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-3f664-")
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
AGENTCALL = read("src", "longrun", "tools", "promoted", "agentcall.py")

check("P1a the retired grouping helper exists and groups nobody",
      callable(getattr(A, "_dispatch_key", None))
      and A._dispatch_key({"action": "dispatch", "agent": "A48", "aim": "g"}) is None
      and A._dispatch_key({"action": "tool", "tool": "dispatch",
                           "args": {"to": "A49", "aim": "g"}}) is None, "")
check("P1b no ThreadPoolExecutor dispatch grouping survives in the batch lane",
      "setdefault(_dispatch_key" not in AGENT, "")
check("P1c concurrency is one job with N workers (agentcall.launch agents:[...])",
      '_arch.execute("job.create"' in AGENTCALL and '"agents": workers' in AGENTCALL, "")
check("P2a agentcall.launch wait:true is bounded like job.wait",
      '_arch.execute("job.wait"' in AGENTCALL and "timeout_secs" in AGENTCALL, "")
check("P2b the retired helper never waits (no inline join)",
      A._dispatch_wait() == 30 and "while _waited < _wait" not in AGENT, A._dispatch_wait())
check("P3 the prompt says never sleep/poll and names the bounded wait",
      "never `sleep`/poll `job.get`" in PROMPTS and "same engine as `job.wait`" in PROMPTS, "")

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
