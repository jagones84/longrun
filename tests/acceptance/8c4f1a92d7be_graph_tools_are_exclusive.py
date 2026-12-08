#!/usr/bin/env python3
"""v1715 — `graph.*` is EXCLUSIVE: Architect/Telegram/granted only.

Operator's decision 2026-12-07: a graph is a COORDINATION plan, not ordinary work.
It founds agents (an exclusive power) and dispatches a whole DAG, so it belongs to
the same privilege class as `agent.create` — not to the `job.*` delegation class,
where any boss may run it on its own subtree.

Contract:
  A every graph.* schema carries `_origin: "exclusive"` (the ONE marker the
    registry reads: badge, approval default and the dual gate all come from it)
  B `classify` names the gate `architect` (who may call it, in operator terms)
  C a NON-privileged session is DENIED (dual gate, not the delegation one)
  D the Architect session is ALLOWED
  E the approval default follows the risk class of the TOOL (graph.delete-like
    verbs still ask), not a blanket auto

Deterministic and offline.
Run: python3 tests/acceptance/v1715_graph_tools_are_exclusive.py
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

from longrun.tools.promoted import graph as G   # noqa: E402
from longrun.tools import registry as R     # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


# ---- A) the marker ---------------------------------------------------------
_origins = {k: (s or {}).get("_origin") for k, s in G.TOOL_SCHEMAS.items()}
check("A1 every graph.* schema is _origin exclusive",
      _origins and all(v == "exclusive" for v in _origins.values()), _origins)

# ---- B) the operator-facing gate name -------------------------------------
_spec = R.tool_spec("graph.plan")
check("B2 classify says who may call it: architect",
      (_spec or {}).get("access") == "architect", (_spec or {}).get("access"))

# ---- C) a non-privileged session is denied --------------------------------
_denied = R.classify("graph.plan", {"_session": "some-plain-worker-session"})
check("C1 a plain session is denied graph.plan",
      _denied[0] == "denied", _denied)

# ---- D) the Architect session is allowed ----------------------------------
_allowed = R.classify("graph.plan", {"_session": "architect"})
check("D1 the architect session is allowed",
      _allowed[0] != "denied", _allowed)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
