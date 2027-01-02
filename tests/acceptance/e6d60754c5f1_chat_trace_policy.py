#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract ((RED) — the CHAT path revalidates delegation too (trace policy, DR-S).) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""e6d60754c5f1 (RED) — the CHAT path revalidates delegation too (trace policy, DR-S).

`config/trace_policy.yaml` turns on M3a R1/R2 (`agent/trace_policy.escalate`):
  R1 delegation-revalidation — an auto call whose args cite a phantom `sub_<10hex>`
     id escalates to `required`;
  R2 consent-cumulative — past `consent_budget` already-approved mutating calls,
     every auto escalates to `required`.
The RUN path (`api_v02.tool_action`) applied it; `gated_call` — the door the CHAT
loop and `POST /api/tools/call` both use — did NOT, so a standing auto-approval that
the policy refuses on a run was auto-approved on a chat. DR-S: both paths now share
ONE body (`_trace_policy_escalation`).

Contract:
  A) a chat `gated_call` citing a phantom subagent id becomes `pending`;
  B) R2: a chat call with the consent budget already spent becomes `pending`;
  C) a plain call, a budget=0 config and an `enabled: false` config stay `executed`;
  D) the chat path calls the shared body; the run path keeps its wrapper.

Deterministic: isolated dirs, no model, no network.
Run: python3 tests/acceptance/e6d60754c5f1_chat_trace_policy.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1413-")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "GRAPH_DIR", "EDITS_DIR", "RUNS_DIR",
           "DATA_DIR", "THREADS_DIR", "COSTS_DIR", "MEMORY_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.environ["LONGRUN_" + _k], exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_APPROVALS"] = os.path.join(TMP, "approvals.json")
sys.path.insert(0, os.path.join(REPO, "src"))


def _policy(name, **fields):
    p = os.path.join(TMP, name)
    body = {"enabled": True, "delegation_revalidation": True, "consent_budget": 0,
            "intent_fence": False}
    body.update(fields)
    with open(p, "w", encoding="utf-8") as f:
        f.write("\n".join("%s: %s" % (k, str(v).lower()) for k, v in body.items()))
    os.environ["LONGRUN_TRACE_POLICY"] = p
    return p


from longrun.core import api_v02 as API      # noqa: E402
from longrun.tools import registry as REG     # noqa: E402

REG._external_tools = lambda: {}              # no sockets

FAILED = []
CHECKS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" — %s" % (detail,)) if detail else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


def status(args, trace=None):
    return API.gated_call("fs.read", args, run_id=None, wait=False,
                          announce=False, trace=trace).get("status")


# ── A · R1: a phantom subagent id escalates on the chat path ────────────────
_policy("r1.yaml")
s = status({"path": "note-sub_deadbeef01.txt"})
check("A1 a chat call citing a phantom subagent id is pending (R1)", s == "pending", s)
s = status({"path": "notes.txt"})
check("A2 a plain chat call is not over-escalated", s != "pending", s)

# ── B · R2: the consent budget escalates on the chat path ───────────────────
_policy("r2.yaml", delegation_revalidation=False, consent_budget=1)
_spent = [{"action": "tool", "tool": "fs.write", "args": {},
           "tool_result": {"approval_status": "approved"}}]
s = status({"path": "notes.txt"}, trace=_spent)
check("B1 a chat call past the consent budget is pending (R2)", s == "pending", s)
_policy("r2off.yaml", delegation_revalidation=False, consent_budget=0)
s = status({"path": "notes.txt"}, trace=_spent)
check("B2 budget=0 (off) does not escalate", s != "pending", s)

# ── C · a disabled policy fails open ────────────────────────────────────────
_policy("off.yaml", enabled=False)
s = status({"path": "note-sub_deadbeef01.txt"})
check("C1 enabled:false fails open (no escalation)", s != "pending", s)

# ── D · wiring: one body, two callers ───────────────────────────────────────
_src = open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"),
            encoding="utf-8").read()
check("D1 the chat path calls the shared trace-policy body",
      "_trace_policy_escalation(args, trace)" in _src)
check("D2 the run-path wrapper still routes through the shared body",
      "return _trace_policy_escalation(args, getattr(st, \"trace\", None))" in _src)

print("\n%d/%d checks passed" % (len(CHECKS) - len(FAILED), len(CHECKS)))
if FAILED:
    print("FAILED: " + ", ".join(FAILED))
    sys.exit(1)
