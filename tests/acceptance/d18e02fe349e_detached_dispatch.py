#!/usr/bin/env python3
"""d18e02fe349e — detached delegation lives in `agentcall.launch`, not a harness action.

History (2026-11-08, operator): *"if during a dispatch I ask something else to the agent
making the dispatch, it goes on queue … a dispatch can be done independently"* — the
dispatch became a JOB (assigned_by = the dispatcher, reply delivered through
util.inbox.deliver: queued/steer if busy, a new turn if idle) instead of parking the
delegating turn. 2026-12-12 (evo/retire-dispatch): the harness no longer dispatches at
all; `agentcall.launch` OWNS that engine — detached by default, same job layer, same
inbox delivery, `assigned_by` stamped from the calling agent, bounded `wait:true`.
Deterministic, no model, no network, no server.
Run: python3 tests/acceptance/d18e02fe349e_detached_dispatch.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


AGENT = read("src", "longrun", "agent", "agent.py")
AGENTCALL = read("src", "longrun", "tools", "promoted", "agentcall.py")
INBOX = read("src", "longrun", "util", "inbox.py")

check("D1 the harness keeps no detached job wrapper (reply never arrives via a chat action)",
      "def _dispatch_detached" in AGENT
      and "JOBS.create" not in AGENT
      and "inbox" not in AGENT.split("def _dispatch_detached")[1][:600], "")
check("D2 agentcall.launch creates the job through the gated engine",
      '_arch.execute("job.create"' in AGENTCALL
      and '_arch.execute("job.dispatch"' in AGENTCALL, "")
check("D3 the job carries assigned_by = the calling agent (who sent work to whom)",
      'j_args["assigned_by"] = _by' in AGENTCALL
      and "assigned_by=me.get(\"id\")" not in AGENT, "")
check("D4 the launch banner rides the ONE delivery line (inbox.report) and forbids duplicates",
      "_inbox_mod.report(" in AGENTCALL
      and "no duplicate launched" in AGENTCALL, "")
check("D5 delivery is busy -> steer, idle -> turn (shared engine, never lost)",
      "push_steer" in INBOX and "deliver" in INBOX, "")
check("D6 the launch is detached by default and wait:true is bounded",
      '"mode": "dispatched" if ran else "staged"' in AGENTCALL
      and "max(5.0, min(timeout, 3600.0))" in AGENTCALL, "")

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
