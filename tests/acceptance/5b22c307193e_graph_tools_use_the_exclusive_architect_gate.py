#!/usr/bin/env python3
"""5b22c307193e — graph tools use the exclusive Architect gate.

WHY: the graph factory founds agents and dispatches a whole DAG. A coordinator
grant based only on having direct reports is broader than the operator-approved
Architect/explicit-grant permission class.

Run: python3 tests/acceptance/5b22c307193e_graph_tools_use_the_exclusive_architect_gate.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-graph-exclusive-")
for key, name in (("LONGRUN_DATA_DIR", "data"),
                  ("LONGRUN_SESSIONS_DIR", "sessions"),
                  ("LONGRUN_CONFIG_DIR", "config"),
                  ("LONGRUN_DB", "events.db")):
    os.environ[key] = os.path.join(TMP, name)
    if not name.endswith(".db"):
        os.makedirs(os.environ[key], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import agents  # noqa: E402
from longrun.agent import architect as architect_module  # noqa: E402
from longrun.memory import stores  # noqa: E402
from longrun.tools import registry  # noqa: E402
from longrun.tools import tools  # noqa: E402
from longrun.tools.promoted import graph  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


stores.get_or_create_session("graph-boss", "Graph boss")
agents.REGISTRY.designate("graph-root", name="Graph root")
agents.REGISTRY.designate("graph-boss", name="Graph boss",
                          reports_to="graph-root")
agents.REGISTRY.designate("graph-child", name="Graph child",
                          reports_to="graph-boss")

origins = {name: schema.get("_origin")
           for name, schema in graph.TOOL_SCHEMAS.items()}
check("A1 every graph tool declares the exclusive origin",
      # 2026-12-12: the namespace grew by design — graph.agentcall (the fused
      # launch) is the 9th verb, same gate as the other eight.
      len(origins) == 9 and set(origins.values()) == {"exclusive"}, origins)

spec = registry.tool_spec("graph.plan")
check("A2 the catalogue identifies graph tools as Architect-only",
      spec.get("origin") == "exclusive" and spec.get("access") == "architect",
      {key: spec.get(key) for key in ("origin", "access")})

boss = registry.classify("graph.plan", {"_session": "graph-boss"})
check("A3 the denied session is a real non-top coordinator",
      bool(agents.REGISTRY.reports_of("graph-boss"))
      and not agents.REGISTRY.is_top("graph-boss"))
check("A4 a coordinator without an explicit grant is denied",
      boss[0] == "denied", boss)

architect = registry.classify("graph.plan", {"_session": "architect"})
check("A5 the Architect is allowed",
      architect[0] != "denied", architect)

dispatched = tools.execute("graph.status", {}, run_id="architect")
check("A6 an authorized promoted graph handler still executes",
      dispatched.get("ok") is True and dispatched.get("exit_code") != 127,
      dispatched)

cancel = registry.tool_spec("graph.cancel")
cleanup = registry.tool_spec("graph.cleanup")
status = registry.tool_spec("graph.status")
check("A7 destructive graph verbs ask for approval, status stays automatic",
      cancel.get("approval") == "required"
      and cleanup.get("approval") == "required"
      and status.get("approval") == "auto",
      {key: spec.get("approval") for key, spec in
       (("cancel", cancel), ("cleanup", cleanup), ("status", status))})

check("A8 graph tools and their namespace are protected from self-policy edits",
      architect_module.is_exclusive_name("graph.plan")
      and architect_module.is_exclusive_name("graph"))

_promoted_tools = registry._promoted_tools
registry._promoted_tools = lambda: (_ for _ in ()).throw(RuntimeError("catalog down"))
try:
    fail_closed = architect_module.is_exclusive_name("graph")
finally:
    registry._promoted_tools = _promoted_tools
check("A9 a catalog failure does not open the graph namespace policy gate",
      fail_closed)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
