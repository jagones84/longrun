#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a turn cannot CLOSE while a FAILED delegation leaves its node open) — pins wording/structure/call-shape in agent; drift reddens it with the behaviour intact
"""2df700e11b31 — a turn cannot CLOSE while a FAILED delegation leaves its node open

Operator (2026-12-14, img5): *"why did architect finish the turn abruptly after a tool
failure? that is NOT how this harness works!"* — the child was truncated
(`FAILED: SUBAGENT TRUNCATED: TERMINATION=MAX_STEPS`), the observation said the step
was NOT done, and the turn ended anyway with the step dangling.

The JAG-320 `done` guard already refused to mark such a step `done`; the gap was the
CLOSE path (a prose / `finish` answer). `agent._failed_delegation_gate` is its twin: it
forces ONE of three real outcomes inside the SAME bounded close budget
(`_close_todo_max`), and past the bound the turn stops with the typed reason
`delegation_failed` — never a silent `open_todos`/`blocked`.

This pin drives the real predicate with an injected graph (no store, no model, no
server) and then asserts the close path consults it.

NOTE 2026-12-14: this test was minted as an EMPTY STUB (0 checks, always green) by the
first worker pass and rewired by hand — a pin that cannot fail is worthless.

Run: python3 tests/acceptance/2df700e11b31_parent_turn_does_not_close_while_a_failed_delegation_leaves_its_node_open.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-fdg-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_SUBAGENT_DIR"] = os.path.join(TMP, "subagents")
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_GRAPH_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:200]) if detail and not ok else ""))


from longrun.core import server as _server  # noqa: E402,F401 — binds the prompt consts first
from longrun.agent import agent as A  # noqa: E402
from longrun.plan import taskgraph as TG  # noqa: E402

_ORIG = (TG.load, TG.plan_nodes, TG.OPEN_STATUSES)
OPEN = sorted(TG.OPEN_STATUSES)[0]


def _install(nodes):
    TG.load = lambda sid: {"nodes": list(nodes)}
    TG.plan_nodes = lambda g: list(g.get("nodes") or [])


def _restore():
    TG.load, TG.plan_nodes, TG.OPEN_STATUSES = _ORIG


SESS = {"id": "s-fdg"}
try:
    # --- A: an OPEN node whose delegation FAILED forces a real outcome ----------
    _install([{"id": "n1", "status": OPEN, "delegation": {"ok": False, "reason": "max_steps"}}])
    g = A._failed_delegation_gate(SESS, 0, 4)
    check("A1 a failed delegation with its node OPEN is seen", g.get("open") == ["n1"], g)
    check("A2 inside the budget it FORCES a decision instead of closing",
          g.get("continue") is True and g.get("reason") == "failed_delegation", g)
    check("A3 the gate is pure (a second call gives the same verdict)",
          A._failed_delegation_gate(SESS, 0, 4) == g)

    # --- B: past the bound it stops, but with a TYPED, visible reason -----------
    gb = A._failed_delegation_gate(SESS, 4, 4)
    check("B1 past the close budget the turn may stop", gb.get("continue") is False, gb)
    check("B2 the stop names the failure, never a bare open_todos/blocked",
          gb.get("reason") == "delegation_failed", gb)

    # --- C: a SUCCESSFUL delegation is not policed -----------------------------
    _install([{"id": "n2", "status": OPEN, "delegation": {"ok": True}}])
    check("C1 an ok delegation never blocks the close",
          A._failed_delegation_gate(SESS, 0, 4).get("continue") is False)

    # --- D: a node with no delegation record at all is ignored ----------------
    _install([{"id": "n3", "status": OPEN}])
    check("D1 a node that was never delegated is ignored",
          A._failed_delegation_gate(SESS, 0, 4) == {"open": [], "continue": False, "reason": None})

    # --- E: a CLOSED node carrying a failed delegation is not resurrected ------
    _install([{"id": "n4", "status": "done", "delegation": {"ok": False}}])
    check("E1 a done node is not re-opened by the gate",
          A._failed_delegation_gate(SESS, 0, 4).get("open") == [])

    # --- F: the guard never breaks a turn when the graph is unreadable ---------
    def _boom(*_a, **_kw):
        raise RuntimeError("unreadable graph")
    TG.load = _boom
    check("F1 an unreadable graph is a no-op, never a crash",
          A._failed_delegation_gate(SESS, 0, 4) == {"open": [], "continue": False, "reason": None})
finally:
    _restore()

# --- G: the CLOSE path really consults it, and types the stop ---------------
SRC = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"), encoding="utf-8").read()
check("G1 the gate is built for the current close round",
      "_failed_delegation_gate(sess, _close_todo_rounds, _close_todo_max)" in SRC)
check("G2 its demand takes precedence over the generic close forcing",
      'reason": "failed_delegation"' in SRC and 'failed_delegation' in SRC)
check("G3 the terminal stop reason is typed",
      '_kg_stop_reason = "delegation_failed"' in SRC)
check("G4 the demand names the THREE real outcomes",
      "RETRY the delegation" in SRC and "do the work YOURSELF" in SRC
      and "mark the step 'blocked'" in SRC)
check("G5 it stays bounded by the EXISTING close budget (no new loop)",
      "_close_todo_max" in SRC and "_failed_delegation_gate(sess, _close_todo_rounds"
      in SRC)

_BAD = RESULTS.count(False)
print("\n%d/%d checks passed%s" % (len(RESULTS) - _BAD, len(RESULTS),
                                  "" if not _BAD else " — FAILED"))
sys.exit(1 if _BAD else 0)
