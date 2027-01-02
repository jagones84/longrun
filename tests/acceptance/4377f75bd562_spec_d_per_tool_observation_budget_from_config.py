#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (spec D point 10b: a PER-TOOL observation budget in config.) — pins wording/structure/call-shape in agent; drift reddens it with the behaviour intact
"""4377f75bd562 — spec D point 10b: a PER-TOOL observation budget in config.

Measured at HEAD 400391c8: context budgeting had ONE global cap
(`context.tool_obs_limit`, offload head+tail+decisive lines, visible marker,
file offload — all present and pinned elsewhere). Missing frontier pattern:
a per-tool override, so a noisy tool (shell) can be tightened and a quiet one
(fs.read) loosened without moving the global budget for every tool.

Contract: `context_limits.tool_obs_limit_for(tool, override=None)` resolves
`tool_obs_limits[<tool>]` (its own top-level block in
config/tools.yaml, same resolution chain as every other limit) and falls back to the global `tool_obs_limit`.
The agent's single-call observation gate uses it (source wiring guard).

Run: python3 tests/acceptance/4377f75bd562_spec_d_per_tool_observation_budget_from_config.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.model import context_limits as cl  # noqa: E402
from longrun.util.dataio import load_yaml  # noqa: E402

check("A1 the per-tool resolver exists", hasattr(cl, "tool_obs_limit_for"))
if hasattr(cl, "tool_obs_limit_for"):
    over = {"tool_obs_limit": 16000, "tool_obs_limits": {"shell": 4000}}
    check("A2 a configured tool gets its own budget",
          cl.tool_obs_limit_for("shell", override=over) == 4000,
          cl.tool_obs_limit_for("shell", override=over))
    check("A3 an unconfigured tool falls back to the global budget",
          cl.tool_obs_limit_for("fs.read", override=over) == 16000,
          cl.tool_obs_limit_for("fs.read", override=over))
    check("A4 a garbage per-tool value falls back to the global budget",
          cl.tool_obs_limit_for("shell", override={"tool_obs_limit": 16000,
                                                   "tool_obs_limits": {"shell": "x"}}) == 16000)
    check("A5 no override at all still resolves (shipped config chain)",
          cl.tool_obs_limit_for("shell") >= 1, cl.tool_obs_limit_for("shell"))

check("B1 the per-tool schema is a SEPARATE block (context: stays int-only, d9ec rule)",
      isinstance(cl.TOOL_OBS_LIMITS_DEFAULTS, dict)
      and "tool_obs_limits" not in cl.DEFAULTS)
with open(os.path.join(REPO, "config", "tools.yaml"), encoding="utf-8") as f:
    tools_yaml = load_yaml(f.read(), default={}) or {}
check("B2 config/tools.yaml carries a top-level tool_obs_limits block",
      isinstance(tools_yaml.get("tool_obs_limits"), dict),
      list(tools_yaml.keys()))

agent_src = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
                 encoding="utf-8").read()
check("B3 the agent observation gate resolves the budget per tool",
      "tool_obs_limit_for" in agent_src)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
