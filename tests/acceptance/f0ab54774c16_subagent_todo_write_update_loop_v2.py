"""Acceptance: the v2 agent loop's todo bookkeeping actually works.

Measured 2026-12-13 (sub_5f024099d4): a v2 subagent called todo.write and the
dispatcher answered "todo.write: graph updated" while creating NOTHING; a later
todo.update fell through to "unknown action". The child could never keep its own
task list, so a todo-driven child plan was fiction.

This test pins the dispatcher contract directly (no model in the loop):
  * todo.write creates real nodes on the run graph and returns their ids;
  * todo.update advances a node doing -> done with evidence, and refuses a
    'done' without evidence;
  * both refuse cleanly with no run graph (no run_id).
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))

from longrun.agent import agent as agent_mod  # noqa: E402
from longrun.plan import taskgraph  # noqa: E402


def test_todo_write_creates_real_nodes(tmp_path, monkeypatch):
    """todo.write on a run graph creates one node per label and reports ids."""
    monkeypatch.setattr(taskgraph, "ensure", lambda run_id, session_id=None, goal=None: _fresh_graph())
    monkeypatch.setattr(agent_mod, "taskgraph", taskgraph)
    obs = agent_mod.apply_agent_action(
        {"action": "todo.write",
         "todos": [{"label": "step one"}, {"label": "step two", "deps": ["step one"]}]},
        run_id="run-test-1", session="sess-test")
    assert "2 step(s) created" in obs, obs
    assert "step one" in obs and "step two" in obs, obs


def test_todo_update_advances_and_requires_evidence(tmp_path, monkeypatch):
    """todo.update moves a node to done only WITH evidence; refuses without."""
    graph = _fresh_graph()
    monkeypatch.setattr(taskgraph, "ensure", lambda run_id, session_id=None, goal=None: graph)
    monkeypatch.setattr(agent_mod, "taskgraph", taskgraph)
    n1 = taskgraph.add_node(graph, "the only step", source="test")
    obs = agent_mod.apply_agent_action(
        {"action": "todo.update", "steps": [{"id": n1["id"], "status": "doing"}]},
        run_id="run-test-2", session="sess-test")
    assert "1/1 step(s) updated" in obs, obs
    obs = agent_mod.apply_agent_action(
        {"action": "todo.update", "steps": [{"id": n1["id"], "status": "done"}]},
        run_id="run-test-2", session="sess-test")
    assert "refusing 'done' without evidence" in obs, obs
    obs = agent_mod.apply_agent_action(
        {"action": "todo.update",
         "steps": [{"id": n1["id"], "status": "done", "evidence": "file written and read back"}]},
        run_id="run-test-2", session="sess-test")
    assert "1/1 step(s) updated" in obs, obs


def test_todo_actions_refuse_without_run_graph():
    """Without run_id both actions refuse cleanly instead of silently no-oping."""
    obs = agent_mod.apply_agent_action({"action": "todo.write", "todos": [{"label": "x"}]})
    assert obs.startswith("todo.write error"), obs
    obs = agent_mod.apply_agent_action({"action": "todo.update", "steps": [{"id": "n1", "status": "doing"}]})
    assert obs.startswith("todo.update error"), obs


def _fresh_graph():
    """An empty in-memory graph with the shape taskgraph functions expect."""
    return {"nodes": [], "edges": [], "run_id": "run-test", "session_id": "sess-test",
            "meta": {"run_id": "run-test"}}
