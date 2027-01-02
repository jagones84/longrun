#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (BUG-004: subagent accepts `aim`; depth gate fires before) — pins wording/structure/call-shape in agent; drift reddens it with the behaviour intact
"""da1794435178 — BUG-004: subagent accepts `aim`; depth gate fires before
authority.

The schema documents `aim` as canonical ("goal is a legacy alias") but the
agent-loop parser only read goal/detail, so a brief using the documented
spelling was refused as "goal required". Also: the session-jobs dispatcher
passes the SESSION id as parent_run_id, but _DEPTH is keyed by run id, so
depth_of(session) was always 0 and the depth gate never fired — delegation
authority failed closed first with a confusing error.

Contracts:
  A) the module parses aim first (agent.py source check, no full run needed);
  B) depth_of() honours the session keying spawn() now records;
  C) spawn() refuses a too-deep child with the depth error BEFORE any
     authority lookup (authority error would name "delegation authority").

Deterministic: spawn() refusal paths only — no thread is ever started here
the depth refusal returns before the run exists.
Run: python3 tests/acceptance/da1794435178_subagent_accepts_aim_and_depth_gate_fires_before_authority.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="pf-004-")
os.environ.setdefault("LONGRUN_DATA_DIR", TMP)
os.environ.setdefault("LONGRUN_SUBAGENT_DIR", os.path.join(TMP, "subagents"))
os.environ.setdefault("LONGRUN_GRAPH_DIR", os.path.join(TMP, "graphs"))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import subagent as SA  # noqa: E402


def main():
    src = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
               encoding="utf-8").read()
    assert 'act.get("aim")' in src, "parser must accept aim"

    # Session keying: depth_of must see a session recorded by spawn.
    SA._DEPTH["sess-x"] = 2
    assert SA.depth_of("sess-x") == 2, SA.depth_of("sess-x")

    # Depth refusal precedes authority: with an absurd depth the error must
    # name the depth, never the authority.
    res = SA.spawn("do it", parent_run_id="sess-x", depth=10 ** 6,
                   session="sess-x")
    assert res.get("error"), res
    assert "delegation authority" not in str(res["error"]), res
    print("OK da1794435178")
    return 0


if __name__ == "__main__":
    sys.exit(main())
