#!/usr/bin/env python3
"""8aeb6615e21d — graph guidance follows the exclusive permission grant.

The team roster and `dispatch` belong to coordinators. `graph.*` can found agents
and dispatch a whole DAG, so only Architect/explicitly granted sessions may see
those instructions.

Run: python3 tests/acceptance/8aeb6615e21d_coordinator_prompt_names_graph_tools.py
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
TMP = tempfile.mkdtemp(prefix="sf-v1715-")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.model import prompt as P          # noqa: E402
from longrun.agent import agents as A          # noqa: E402
from longrun.memory import stores  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


A.REGISTRY.designate("probe-root", name="probe-root")
A.REGISTRY.designate("probe-boss", name="probe-boss", reports_to="probe-root")
A.REGISTRY.designate("probe-leaf", name="probe-leaf", reports_to="probe-boss")

boss = P._provider_role({"id": "probe-boss"}, "/tmp", {})
grant = stores.get_or_create_session("probe-boss", "Graph boss")
grant["allow_architect"] = True
stores.save_session(grant)
granted = P._provider_role(grant, "/tmp", {})
leaf = P._provider_role({"id": "probe-leaf"}, "/tmp", {})

# ---- A) an ungranted coordinator sees no exclusive instructions ------------
check("A1 a non-top coordinator still sees its org and dispatch guidance",
      "## Your team (org chart" in boss
      and "reaches your DIRECT reports ONLY" in boss)
check("A2 a coordinator without a grant does NOT see GRAPH TOOLS",
      "GRAPH TOOLS" not in boss, boss[-2000:])

# ---- B) an explicit grant adds the graph-specific guidance -----------------
check("B1 a granted coordinator sees the GRAPH TOOLS paragraph",
      "GRAPH TOOLS" in granted, granted[-2000:])
check("B2 the granted prompt names graph.plan / start / dispatch / status / cleanup",
      all(w in granted for w in ("graph.plan", "graph.start", "graph.dispatch",
                              "graph.status", "graph.cleanup")),
      [w for w in ("graph.plan", "graph.start", "graph.dispatch",
                   "graph.status", "graph.cleanup") if w not in granted])
check("B3 the grant prompt keeps the REUSE rule",
      "REUSES" in granted, granted[-2000:])

# ---- C) a leaf sees neither team nor exclusive graph instructions ----------
check("C1 a leaf prompt does NOT name the GRAPH TOOLS",
      "GRAPH TOOLS" not in leaf, leaf[-1500:])
check("C2 a leaf sees neither dispatch nor graph guidance",
      "reaches your DIRECT reports ONLY" not in leaf
      and "GRAPH TOOLS" not in leaf, leaf[-1500:])

check("D1 the when-to-choose rule appears only in the granted prompt",
      "WHEN TO CHOOSE" in granted and "WHEN TO CHOOSE" not in boss)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
