#!/usr/bin/env python3
"""29941f2434c6 — the depth refusal names the cap; every spawn path passes depth.

Weird-test Round 3 (2026-12-14) against the register:
- BUG-034: the depth refusal ("max subagent depth reached") omitted the cap
  value, so neither the model nor the operator could act on it.
- BUG-032: the depth gate only fired on spawn doors that passed `depth=`.
  `/api/subagent/spawn` and the swarm worker spawn passed nothing (depth=0
  default), so nesting was unbounded on those paths.

Pins:
1. The refusal names the configured cap (`cap <n>`, read from the same config
   `depth_allowed` reads — never a second number).
2. The API spawn door passes `depth_of(run)+1`.
3. The swarm workers record `depth=1`.
4. `depth_allowed` itself is unchanged (gate semantics preserved).

Deterministic: source-text pins + pure `depth_allowed` behaviour (no spawn,
no model — spawning would spend a model turn).

Run: python3 tests/acceptance/29941f2434c6_the_depth_refusal_names_the_cap_and_every_spawn_path_passes_depth.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
sys.path.insert(0, REPO)

FAILS = []


def check(label, cond, detail=""):
    if cond:
        print("PASS %s" % label)
    else:
        print("FAIL %s  %s" % (label, str(detail)[:300]))
        FAILS.append(label)


def src(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as fh:
        return fh.read()


sub_src = src("src/longrun/agent/subagent.py")
check("the depth refusal names the cap",
      "max subagent depth reached (cap %d)" in sub_src
      and '_kg.cfg()["subagent_max_depth"]' in sub_src)
check("the refusal's cap comes from the live config, not a literal",
      "cap %d" in sub_src and sub_src.count("subagent_max_depth") >= 2)

api_src = src("src/longrun/core/api_v02.py")
check("the HTTP spawn door passes depth",
      "depth=_SUBAGENT.depth_of(body.get(\"run_id\")) + 1" in api_src)

swarm_src = src("src/longrun/agent/swarm.py")
check("swarm workers record depth=1",
      "model=model, depth=1)" in swarm_src)

from longrun.agent import subagent

check("depth_allowed(0) true, depth_allowed(3) false at the shipped cap",
      subagent.depth_allowed(0) is True and subagent.depth_allowed(3) is False)

tools_yaml = src("config/tools.yaml")
check("no Italian prose left in config/tools.yaml (BUG-031)",
      "Controlla" not in tools_yaml and "profondita" not in tools_yaml
      and "tetto di tempo" not in tools_yaml and "Quando attivo" not in tools_yaml
      and "stima la difficolta" not in tools_yaml and "Se l'harness" not in tools_yaml)
check("the three re-translated values are unchanged",
      "keepgoing_max: 16" in tools_yaml and "subagent_max_depth: 3" in tools_yaml
      and "max_wall_secs: 7200" in tools_yaml)

print("\n%d checks, %d failed" % (8, len(FAILS)))
sys.exit(1 if FAILS else 0)
