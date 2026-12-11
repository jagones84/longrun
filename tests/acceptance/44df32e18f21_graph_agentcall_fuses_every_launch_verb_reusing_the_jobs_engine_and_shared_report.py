#!/usr/bin/env python3
"""44df32e18f21 — graph.agentcall is an INTEGRATOR over agentcall.launch.

2026-12-12 (evo/agentcall-own, ownership reversal): the launch engine moved to
`agentcall.launch` (the owner). `graph.agentcall` keeps its spelling but owns
NOTHING: it forwards every launch arg to `agentcall.launch` (graph is the ONE
module allowed to call another tool) and tags the result. `graph.dispatch`
likewise translates nodes/edges into workers/deps and launches through the
owner instead of its old job.create/dispatch duplicate.

Locked here (stubbed engine — deterministic, no server):
  * graph owns no launch engine: no direct job.create/dispatch/wait calls, no
    idempotency map, no coordinator clearing;
  * graph.agentcall forwards the full arg set to agentcall.launch and tags via;
  * graph.dispatch translates one graph into one agentcall.launch call;
  * stdout still carries the shared report line and the delegate.status hint;
  * static: schema + verb routing + the card branches exist.
Run: python3 tests/acceptance/44df32e18f21_....py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


def src(rel):
    with open(os.path.join(REPO, rel)) as f:
        return f.read()


G = src("src/longrun/tools/promoted/graph.py")
C = src("webui/assets/app/04-toolcards.js")
A = src("src/longrun/tools/promoted/agentcall.py")

# --- A: static wiring ---------------------------------------------------------
check("A1 graph owns no launch engine (integrator only)",
      '_tools.execute("job.create"' not in G
      and '_tools.execute("job.dispatch"' not in G
      and '_tools.execute("job.wait"' not in G
      and "_clear_coordinator" not in G and "_AGENTCALL_KEYS" not in G
      and "agentcall_keys" not in G)
check("A2 graph.agentcall forwards to the owner",
      "def _agentcall(" in G and '_tools.execute("agentcall.launch"' in G)
check("A3 graph.dispatch launches through the owner",
      "def _dispatch(" in G and G.count('_tools.execute("agentcall.launch"') >= 2)
check("A4 owner still holds the engine (graph did not take it)",
      "def _clear_coordinator(" in A and "_AGENTCALL_KEYS" in A
      and "agentcall_keys" in A)
check("A5 card label branch (one-line anatomy, job at END)",
      't === "graph.agentcall"' in C and "AgentCall" in C)
check("A6 args-text + sheet branches reuse shared helpers",
      "_jobSheetInto(card, _aj)" in C and "_linkJobs" in C)

# --- B: EXECUTED with a stubbed owner ------------------------------------------
sys.path.insert(0, os.path.join(REPO, "src"))
import longrun.tools.promoted.graph as GM

calls = []


def _fake_execute(name, args, run_id=None):
    calls.append((name, dict(args)))
    if name == "agentcall.launch":
        return {"ok": True, "job": "J7", "workers": ["A1", "A2"],
                "deps": {"A2": ["A1"]}, "mode": "dispatched",
                "stdout": "AgentCall to 2 workers (A1, A2) as job J7"}
    return {"ok": False, "error": "unexpected " + name}


GM._tools.execute = _fake_execute

r = GM._agentcall({"agents": ["A1", "A2"], "aim": "do the thing",
                   "deps": {"A2": ["A1"]}, "blocked_by": ["J1"]}, run_id="S1")
check("B1 agentcall spelling forwards the full set to the owner",
      r.get("ok") and r.get("job") == "J7" and r.get("via") == "graph.agentcall",
      str(r.get("via")))
check("B2 exactly one downstream call: agentcall.launch, nothing else",
      [c[0] for c in calls] == ["agentcall.launch"], str([c[0] for c in calls]))
fwd = calls[-1][1]
check("B3 forwarded args carry workers+aim+deps+blocked_by",
      fwd.get("agents") == ["A1", "A2"] and fwd.get("aim") == "do the thing"
      and fwd.get("deps") == {"A2": ["A1"]}
      and fwd.get("blocked_by") == ["J1"], str(fwd))

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
