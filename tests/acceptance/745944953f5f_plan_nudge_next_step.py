#!/usr/bin/env python3
"""745944953f5f — the plan nudge names the NEXT step instead of re-reading the task list.

Measured 2026-12-06 (session `architect`): **21 `nudge` injections**, eight of them
after a single `todo.update` each, every one re-dumping the SAME open list:

    Noted — plan updated (by id). STILL OPEN (7):
      - n14 [todo] Creare il worktree evolve per i fix
      - n15 [todo] Fix P1: …
      …
    Now do the FIRST one: mark it 'doing' before you start it, then 'done' …

The operator: *"sono buttati nel contesto, non devono duplicare ciò che già c'è,
devono essere quindi utili"*. The list is ALREADY re-shown every turn in the
"Harness state (your persistent task list)" block, so the nudge's copy is a second
truth and the boilerplate repeats verbatim.

Contract:
  A an applied update still reads as a plan update and names the NEXT step by id
  B it does NOT re-dump the rest of the list (the Harness state block owns it)
  C the state block still carries every open id (nothing was lost)
  D a no-op still says "Nothing was applied" (38b9a4594c41 F4), a refusal still rides along
  E all-closed and no-plan keep their own wording

Deterministic and offline: `taskgraph.load` is stubbed; no model, no network.
Run: python3 tests/acceptance/745944953f5f_plan_nudge_next_step.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="v1693-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
for d in ("cfg", "data", "graphs"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import agent as A  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:400]) if detail and not ok else ""))


NODES = [
    {"id": "n1", "status": "doing", "label": "probe the endpoint", "plan": 1},
    {"id": "n2", "status": "todo", "label": "write the report", "plan": 1},
    {"id": "n3", "status": "todo", "label": "ship the fix", "plan": 1},
    {"id": "n4", "status": "done", "label": "already finished", "plan": 1},
]

_orig_load = A.taskgraph.load


def _with_graph(nodes, fn):
    A.taskgraph.load = lambda _key=None: {"plan": 1, "nodes": list(nodes)}
    try:
        return fn()
    finally:
        A.taskgraph.load = _orig_load


sess = {"id": "v1693-sess", "messages": []}
nudge = _with_graph(NODES, lambda: A._nudge_open_todos(sess, errors=[], changed=1))

# ---- A/B: the ack names the NEXT step, not the list -------------------------
check("A1 an applied update still reads as a plan update",
      nudge.startswith("Noted — plan updated"), nudge[:80])
check("A2 it names the NEXT open step (id, status, label)",
      "n1" in nudge and "probe the endpoint" in nudge, nudge[:200])
check("B1 it does NOT repeat the list of the steps it did not touch",
      "n2" not in nudge and "write the report" not in nudge
      and "n3" not in nudge and "ship the fix" not in nudge, nudge[:400])
check("B2 the old list header is gone (no second copy of the plan)",
      "STILL OPEN (" not in nudge, nudge[:200])
check("B3 it states how many steps are open",
      "3 step(s) open" in nudge, nudge[:200])

# ---- C: the state block still owns the full list ----------------------------
_state = _with_graph(NODES, lambda: A.state_block(session_id="v1693-sess"))
check("C1 the Harness state block still carries every open id",
      all(i in _state for i in ("n1", "n2", "n3")) and "n4" not in _state,
      _state[:300])

# ---- D: no-op and refusals keep their meaning ------------------------------
_noop = _with_graph(NODES, lambda: A._nudge_open_todos(
    sess, errors=["no steps received"], changed=0))
check("D1 a no-op still says 'Nothing was applied'",
      _noop.startswith("Nothing was applied"), _noop[:80])
_ref = _with_graph(NODES, lambda: A._nudge_open_todos(
    sess, errors=["step n9 refused: need evidence"], changed=1))
check("D2 a refusal still rides the nudge verbatim",
      "REFUSED" in _ref and "step n9 refused: need evidence" in _ref, _ref[:300])

# ---- E: the other two branches ---------------------------------------------
_closed = _with_graph([{"id": "n1", "status": "done", "label": "x", "plan": 1}],
                      lambda: A._nudge_open_todos({"id": "v1693-closed",
                                                   "messages": []}, changed=1))
check("E1 every step closed -> the closing sentence",
      _closed.startswith("Noted — every step is now closed"), _closed[:120])
_empty = _with_graph([], lambda: A._nudge_open_todos({"id": "v1693-empty",
                                                      "messages": []}, changed=1))
check("E2 no plan -> asks for one, never a fake list",
      "no current task list" in _empty, _empty[:160])

print("---")
passed = sum(RESULTS)
print("%d/%d PASS" % (passed, len(RESULTS)))
sys.exit(0 if passed == len(RESULTS) else 1)
