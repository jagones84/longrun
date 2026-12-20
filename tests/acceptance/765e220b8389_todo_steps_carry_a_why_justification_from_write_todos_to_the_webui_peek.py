#!/usr/bin/env python3
"""765e220b8389 — todo steps carry a `why` justification, from write_todos to the WebUI peek

WHY: the operator (2026-12-20) — the todo strip truncates every label
("Merge evo/fix-clear-session-stale-ctx a…") and there was NO justification
attached to a step at all: `reason` exists, but only as the why of a
CLOSED (superseded) step. He asked: hover on desktop, long-press on mobile
must show the FULL task text and its justification.

Locked here:
  * schema: `add_node(..., why=...)` stores an optional `why` (<=300 chars);
    nodes created without one carry `why=None` — existing graphs untouched;
  * write path: `apply_write_todos` accepts `why` (or `justification`) per
    item and persists it; `update_node` accepts a `why` patch;
  * the planner prompt (WRITE_TODOS_PROMPT) and the harness action schema
    (todo.write / todo.update) tell the model to write the justification;
  * the model-facing render (`render_todos`) shows `(why: …)`;
  * the WebUI: `_planTitle` (the single hover text) carries the why, the
    detail pane prints label + why, and `_longPress`/`_todoPeek` give the
    strip and the RH rows a long-press peek with full label + why + reason.

Deterministic, no live server, no network.
Run: python3 tests/acceptance/765e220b8389_todo_steps_carry_a_why_justification_from_write_todos_to_the_webui_peek.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TMP = tempfile.mkdtemp(prefix="sf-todowhy-")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DB"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.plan import taskgraph  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


g = taskgraph.ensure("pin-todo-why")

# write path: why + justification alias both land on the node
added = taskgraph.apply_write_todos(g, [
    {"label": "Merge the branch onto trunk", "deps": [],
     "why": "the fix is done and the team is blocked on it"},
    {"label": "Restart the service", "deps": [0],
     "justification": "merged code is not live until the restart"},
    {"label": "Legacy step without a why", "deps": []},
], source="pin")
by_label = {n["label"]: n for n in added}
check("write: why persisted",
      by_label["Merge the branch onto trunk"].get("why")
      == "the fix is done and the team is blocked on it")
check("write: justification alias persisted",
      by_label["Restart the service"].get("why")
      == "merged code is not live until the restart")
check("write: no why -> None (existing graphs untouched)",
      by_label["Legacy step without a why"].get("why") is None)

# persisted on disk, not just in memory
g2 = taskgraph.load("pin-todo-why")
n1 = taskgraph.find(g2, label="Merge the branch onto trunk")
check("why survives a reload", bool(n1) and n1.get("why", "").startswith("the fix is done"))

# update path
n3 = taskgraph.update_node(g2, by_label["Legacy step without a why"]["id"],
                           why="added later by the operator")
check("update: why patch lands", n3.get("why") == "added later by the operator")

# model-facing render carries it
txt = taskgraph.render_todos(g2)
check("render_todos shows the why",
      "(why: the fix is done and the team is blocked on it)" in txt)

# planner prompt + harness schema instruct the model to write it
check("WRITE_TODOS_PROMPT carries the why field",
      '"why"' in taskgraph.WRITE_TODOS_PROMPT)
from longrun.agent import agent as _agent  # noqa: E402
_w = _agent._harness_action_openai("todo.write")
check("todo.write schema carries why",
      '"why"' in str(_w) or "why" in str(_w))
_u = _agent._harness_action_openai("todo.update")
check("todo.update schema carries why", "why" in str(_u))

# WebUI surfaces
js = open(os.path.join(REPO, "webui/assets/app/13-plan-goal.js"),
          encoding="utf-8").read()
check("webui hover title carries the why", "n.why" in js and "why: " in js)
check("webui has the long-press peek", "_longPress" in js and "_todoPeek" in js)
check("webui strip rows wire the peek", "_todoPeek(n, b)" in js)
check("webui detail pane prints the why", "why: ${esc(n.why)}" in js)

print("== %d/%d passed" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) and RESULTS else 1)
