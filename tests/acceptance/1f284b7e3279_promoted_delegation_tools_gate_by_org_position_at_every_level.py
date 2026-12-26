#!/usr/bin/env python3
"""1f284b7e3279 — promoted delegation tools gate by org position, every level.

2026-12-12 (evo/agentcall-gate, measured live): `architect.execute` read the
gate ONLY from its hand-written `TOOL_SCHEMAS`, which has no promoted tool —
so every `agentcall.*` call fell through to the dual-permission gate. A top
leader passed by its default grant while a mid-level coordinator (reports of
its own) was refused 126, and the model fell back to legacy `dispatch`.
The dispatcher now falls back to the REGISTRY schema-owned `_origin`, so a
promoted delegation tool gets `check_delegation` like `job.*`.

Locked here (isolated stores — deterministic, no model):
  * static: the fallback reads the registry origin; unknown tools still 127;
  * executed: mid coordinator passes a delegate read; the architect session
    passes; an unknown tool is still unknown (127).
  * SUPERSEDED IN PART (operator, 2026-12-16, evo/agentcall-all): agentcall
    is now open to EVERY session — B2/B7 below now pin the leaf PASSING the
    gate and launching. job.* keeps the org-position gate (pin 7597c6d8188c).
Run: python3 tests/acceptance/1f284b7e3279_....py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="pin-gate-")
for k, v in {
    "LONGRUN_AGENTS_FILE": os.path.join(TMP, "agents.json"),
    "LONGRUN_SESSIONS_DIR": os.path.join(TMP, "sessions"),
    "LONGRUN_GRAPH_DIR": os.path.join(TMP, "graphs"),
    "LONGRUN_DB": os.path.join(TMP, "events.db"),
    "LONGRUN_CONFIG_DIR": os.path.join(TMP, "cfg"),
    "LONGRUN_JOBS_FILE": os.path.join(TMP, "jobs.json"),
    "LONGRUN_TEAMS_FILE": os.path.join(TMP, "teams.json"),
    "LONGRUN_MESSAGES_DIR": os.path.join(TMP, "messages"),
}.items():
    os.environ[k] = v
for d in ("sessions", "graphs", "cfg", "messages"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def src(rel):
    with open(os.path.join(REPO, rel)) as f:
        return f.read()


A = src("src/longrun/agent/architect.py")

# --- A: static ---------------------------------------------------------------
check("A1 execute falls back to the registry origin for unknown names",
      "tool_spec" in A and "_origin" in A
      and "TOOL_SCHEMAS.get(tool)" in A)
check("A2 an unreadable catalog denies, never widens",
      "unreadable catalog denies" in A)
check("A3 unknown exclusive tools still answer 127",
      "unknown exclusive tool" in A and "exit_code\", 127" in A
      or 'exit_code": 127' in A)

# --- B: executed — a three-level org ------------------------------------------
from longrun.agent import agents as AG
from longrun.agent import architect as ARCH

lead = AG.REGISTRY.designate("sess-top", name="Top")["agent"]
mid = AG.REGISTRY.designate("sess-mid", name="Mid",
                            reports_to=lead["id"])["agent"]
leaf = AG.REGISTRY.designate("sess-leaf", name="Leaf",
                             reports_to=mid["id"])["agent"]

ok, _ = ARCH.check_delegation("agentcall.read", run_id="sess-mid")
check("B1 mid coordinator passes the delegation gate", ok is True)
ok, why = ARCH.check_delegation("agentcall.launch", run_id="sess-leaf")
check("B2 leaf without reports PASSES agentcall (peer opening, 2026-12-16)",
      ok is True and "peer call" in str(why), str(why)[:80])
ok, _ = ARCH.check_delegation("job.create", run_id="sess-mid")
check("B3 same gate as job.create for the mid level", ok is True)

r = ARCH.execute("agentcall.read", {"agent": mid["id"]}, run_id="sess-top")
check("B4 top passes the gate (handler lives in the promoted module: 127)",
      r.get("ok") is False and r.get("exit_code") == 127
      and not r.get("permission_denied"), str(r.get("error") or "")[:80])
r = ARCH.execute("no.such_tool", {}, run_id="sess-top")
check("B5 unknown tool fails closed at the gate, never widens",
      r.get("ok") is False and r.get("permission_denied") is True, r.get("error"))

from longrun.tools import tools as T
r = T.execute("agentcall.read", {"agent": leaf["id"]}, run_id="sess-mid")
check("B6 dispatcher routes a mid-level delegate read end to end",
      r.get("ok") is True, str(r.get("error") or "")[:80])
r = T.execute("agentcall.launch", {"agent": leaf["id"], "aim": "launch a leaf peer",
                                   "stage_only": True}, run_id="sess-leaf")
check("B7 dispatcher lets a leaf launch (peer opening, 2026-12-16)",
      r.get("ok") is True, str(r.get("error") or "")[:60])

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
