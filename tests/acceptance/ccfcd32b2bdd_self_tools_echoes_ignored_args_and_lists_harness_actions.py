#!/usr/bin/env python3
"""ccfcd32b2bdd — BUG-003 + BUG-014: self.tools echoes unknown args and lists
harness actions.

BUG-003: `self.tools {tool:'fs.read', query:'both'}` silently DROPPED `query`.
Contract: the report carries ignored_args:["query"] + a warning naming it —
on the tool branch AND the query branch.

BUG-014: harness actions were invisible to queries, so `query:'todo plan'`
read as "this harness has no task list". Contract: every query result carries
the fixed actions list (one truth: HARNESS_ACTION_NAMES).

Deterministic: no model, no server, no network.
Run: python3 tests/acceptance/ccfcd32b2bdd_self_tools_echoes_ignored_args_and_lists_harness_actions.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="pf-003-")
os.environ.setdefault("LONGRUN_DATA_DIR", TMP)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import diag  # noqa: E402


def main():
    got = diag.tools_report(tool="fs.read", query="both")
    assert got.get("ignored_args") == ["query"], got
    assert "query" in str(got.get("warning") or ""), got

    got = diag.tools_report(query="todo plan", bogus=1)
    assert got.get("ignored_args") == ["bogus"], got
    actions = got.get("actions") or []
    for want in ("todo.write", "todo.update", "todo.replan", "finish"):
        assert want in actions, (want, actions)

    # No unknown args => no echo (no noise on the happy path).
    got = diag.tools_report(query="fs")
    assert "ignored_args" not in got, got
    print("OK ccfcd32b2bdd")
    return 0


if __name__ == "__main__":
    sys.exit(main())
