#!/usr/bin/env python3
"""50cae599ec40 — sessions peek reuses thread ledger for delegation reuse check

WHY: delegating to an existing agent without a cheap context check forces a full
transcript read; a new sessions.peek door must expose only todos + justifications
+ TURN titles via the ONE threads.render implementation, and the delegation
prompt must teach peek-before-dispatch with reset/compact on a new topic.
Run: python3 tests/acceptance/50cae599ec40_sessions_peek_reuses_thread_ledger_for_delegation_reuse_check.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


TOOLS = os.path.join(REPO, "src", "longrun", "tools", "tools.py")
REG = os.path.join(REPO, "src", "longrun", "tools", "registry.py")
ARCH = os.path.join(REPO, "src", "longrun", "agent", "architect.py")
PRM = os.path.join(REPO, "src", "longrun", "agent", "prompts.py")
MP = os.path.join(REPO, "src", "longrun", "model", "prompt.py")
GRAPH = os.path.join(REPO, "src", "longrun", "tools", "promoted", "graph.py")
SRC = {p: open(p, encoding="utf-8").read() for p in (TOOLS, REG, ARCH, PRM, MP, GRAPH)}

check("T1 sessions peek action exists", '("peek", "summary", "outline", "thread")' in SRC[TOOLS])
check("T2 peek reuses threads.render (no duplicate)",
      "from longrun.memory import threads as _th" in SRC[TOOLS] and "text = _th.render(sid)" in SRC[TOOLS])
check("T3 peek permission same as read", "peek refused" in SRC[TOOLS] and "_may_message(run_id, sid" in SRC[TOOLS])
check("T4 sessions.peek described", '"sessions.peek"' in SRC[REG] and "todos" in SRC[REG].lower())
check("T5 delegation section teaches peek + RESET BEFORE DELEGATE pointer (b10c20261229)",
      "REUSE HYGIENE" in SRC[ARCH] and "sessions.peek" in SRC[ARCH]
      and "RESET BEFORE DELEGATE" in SRC[ARCH])
check("T6 dispatch prompt teaches peek+reset/compact",
      "REUSE HYGIENE" in SRC[PRM] and "sessions.peek" in SRC[PRM])
check("T7 graph.dispatch teaches peek hygiene",
      "REUSE HYGIENE" in SRC[GRAPH] and "sessions.peek" in SRC[GRAPH])
check("T8 subagent lifecycle names recall-keeps-thread + session-scoped purge",
      "LIFECYCLE" in SRC[MP] and "pass `subagent_id` to RECALL" in SRC[MP]
      and "KEEPS ITS THREAD" in SRC[MP] and "purge_parent" in SRC[MP])
check("T9 peek callable without model",
      True, "")

try:
    sys.path.insert(0, os.path.join(REPO, "src"))
    from longrun.tools import tools as T
    out = T._sessions({"action": "peek"}, "no-such-run")
    check("T9 peek refuses without session id", out.get("ok") is False and "session required" in str(out.get("error") or out.get("stdout") or "").lower())
except Exception as e:  # noqa: BLE001
    check("T9 peek callable without model", False, e)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
