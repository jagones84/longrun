#!/usr/bin/env python3
"""v1715 — a COORDINATOR prompt names the graph tools; a leaf prompt does not.

Measured 2026-12-07: graph.* was promoted to Nucleous with origin=delegation (any
agent with at least one direct report may call it), but the coordinator prompt never
mentioned it — a tool an agent cannot see is a tool it will never call. The org-chart
block in `model/prompt.py` is built ONLY when the session has reports, so the GRAPH
TOOLS paragraph lives inside it: a leaf sees nothing new, and the block stays off the
prompt of every non-coordinator.

Contract:
  A a session WITH reports sees the GRAPH TOOLS paragraph, with the verbs and the
    reuse rule (`agent:'A59'` reuses instead of founding)
  B a session with NO reports does not see it (the block is coordinator-only)
  C the dispatch rule is unchanged for both (the new text must not replace it)
  D the when-to-choose rule is present (one teammate -> dispatch; order matters or
    agents must be created -> graph)

Deterministic and offline: a temporary data home, a synthetic two-agent org.
Run: python3 tests/acceptance/v1715_coordinator_prompt_names_graph_tools.py
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
TMP = tempfile.mkdtemp(prefix="sf-v1715-")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.model import prompt as P          # noqa: E402
from longrun.agent import agents as A          # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


A.REGISTRY.designate("probe-leaf", name="probe-leaf", kind="session")
A.REGISTRY.designate("probe-boss", name="probe-boss", kind="session",
                     reports_to="probe-leaf")

boss = P._provider_role({"id": "probe-leaf"}, "/tmp", {})
leaf = P._provider_role({"id": "probe-boss"}, "/tmp", {})

# ---- A) the coordinator sees the new paragraph -----------------------------
check("A1 a coordinator prompt names the GRAPH TOOLS",
      "GRAPH TOOLS" in boss, boss[-2000:])
check("A2 it names graph.plan / start / dispatch / status / cleanup",
      all(w in boss for w in ("graph.plan", "graph.start", "graph.dispatch",
                              "graph.status", "graph.cleanup")),
      [w for w in ("graph.plan", "graph.start", "graph.dispatch",
                   "graph.status", "graph.cleanup") if w not in boss])
check("A3 it states the REUSE rule (agent:'A59' reuses instead of founding)",
      "REUSES" in boss, boss[-2000:])

# ---- B) a leaf does not see it --------------------------------------------
check("B1 a leaf prompt does NOT name the GRAPH TOOLS",
      "GRAPH TOOLS" not in leaf, leaf[-1500:])

# ---- C) the dispatch rule survives, for both ------------------------------
check("C1 the dispatch rule is still in the coordinator prompt",
      "reaches your DIRECT reports ONLY" in boss)
# The dispatch rule lives INSIDE the org-chart block, which is built ONLY for a
# session with reports — so a leaf sees neither the rule nor the graph paragraph.
# That is correct (a leaf has no direct reports to dispatch to); pin it so a future
# edit cannot leak the block onto leaves.
check("C2 a leaf sees NEITHER the dispatch rule NOR the graph paragraph",
      "reaches your DIRECT reports ONLY" not in leaf
      and "GRAPH TOOLS" not in leaf, leaf[-1500:])

# ---- D) the when-to-choose rule is present --------------------------------
check("D1 the when-to-choose rule is stated",
      ("one teammate" in boss and "graph" in boss) or "WHEN TO CHOOSE" in boss,
      boss[-2000:])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
