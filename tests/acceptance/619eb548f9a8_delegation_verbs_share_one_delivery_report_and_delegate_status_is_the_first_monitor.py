#!/usr/bin/env python3
"""619eb548f9a8 — delegation verbs share one delivery report; delegate.status is the first monitor.

2026-12-12: dispatch / graph.dispatch / sessions.send / sessions.goal each
invented their own "how to monitor / wait" phrasing, so the model learned four
different disciplines (and polled job.get in a sleep loop). The fix routes all
of them through inbox.report() and adds delegate.status as the ONE first read.

Locked here:
  * inbox.report() exists and names mode + monitor + bounded wait;
  * agent.py dispatch, tools.py send/goal, graph.py dispatch all call it;
  * architect.py exposes delegate.status (schema + handler + map + reads gate
    + delegation-section line).
Deterministic, no server. Run: python3 tests/acceptance/619eb548f9a8_....py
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


INBOX = src("src/longrun/util/inbox.py")
AGENT = src("src/longrun/agent/agent.py")
TOOLS = src("src/longrun/tools/tools.py")
GRAPH = src("src/longrun/tools/promoted/graph.py")
ARCH = src("src/longrun/agent/architect.py")

# --- A: the shared formatter -------------------------------------------------
check("A1 inbox.report() defined", "def report(mode" in INBOX)
check("A2 report names monitor + bounded wait (never poll)",
      "job.wait" in INBOX and "never `sleep`/poll `job.get`" in INBOX)

# --- B: every verb uses it ----------------------------------------------------
check("B1 dispatch (agent.py) calls inbox.report",
      "inbox" in AGENT and "report(" in AGENT,
      "dispatch must not hand-write its monitor line")
check("B2 sessions.send steer/turn + goal call inbox_mod.report",
      TOOLS.count("report(") >= 3,
      "found %d report( calls" % TOOLS.count("report("))
check("B3 graph.dispatch calls report(",
      "report(" in GRAPH, "graph must not keep its own phrasing")

# --- C: delegate.status is the first monitor -----------------------------------
check("C1 schema present", '"delegate.status"' in ARCH)
check("C2 handler present", "def _delegate_status(" in ARCH)
check("C3 map entry present", '"delegate.status": _delegate_status' in ARCH)
check("C4 read gate includes it", '"delegate.status"' in ARCH and "DELEGATION_READS" in ARCH)
check("C5 delegation section teaches it first",
      "delegate.status {agent}" in ARCH)

# --- D: EXECUTED — report() never raises, formats both shapes ------------------
sys.path.insert(0, os.path.join(REPO, "src"))
try:
    from longrun.util import inbox as inbox_mod
    d = inbox_mod.report("detached", session="A2", job="J7")
    check("D1 detached line names session + job + job.wait",
          "A2" in d and "J7" in d and "job.wait" in d, d[:100])
    m = inbox_mod.report("steer", message_id="M3")
    check("D2 steer line names sessions.wait", "sessions.wait" in m and "M3" in m, m[:100])
    check("D3 report never raises on empty input",
          inbox_mod.report("", session="", job="") != "")
except Exception as e:  # noqa: BLE001 — the pin must report, not crash
    check("D EXECUTED report() imports and runs", False, repr(e))

# --- E: EXECUTED — delegate.status resolves + refuses cleanly -------------------
try:
    import longrun.agent.architect as A
    check("E1 registered in _SUBTOOL_MAP", "delegate.status" in A._SUBTOOL_MAP)
    r = A._delegate_status({"agent": "no-such-agent-xyz"}, caller=None)
    check("E2 unknown agent is a clean refusal, never a crash",
          isinstance(r, dict) and r.get("ok") is False, str(r)[:100])
except Exception as e:  # noqa: BLE001
    check("E EXECUTED delegate.status runs", False, repr(e))

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
