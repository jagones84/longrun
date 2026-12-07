#!/usr/bin/env python3
"""v1715 — `graph.*` is a DELEGATION tool: the org chart gates it, nobody else gets it.

The operator's decision (2026-12-07): promote the graph factory to Nucleous, but only
for COORDINATORS — "solo per i coordinator cioe architect ed telegram". The harness
already has that exact notion: `_origin: "delegation"` (the same marker `job.*`
carries), whose gate is `architect.check_delegation` — an agent with at least one
direct report, over its own subtree, plus the Architect/Telegram whole-org path.

Without the marker the tool lands in the panel's "Built-in" section and EVERY session
is offered it, which contradicts the decision.

Contract:
  A every graph schema carries `_origin: "delegation"`
  B the tool is therefore gated by check_delegation, not by check_dual_permission
  C a leaf agent (no reports) is refused by that gate
  D a coordinator is allowed by that gate
  E the panel's origin key resolves to `delegation` (section "Team jobs · coordinators")

Deterministic and offline: no model, no network, no job.
Run: python3 tests/acceptance/v1715_graph_is_a_delegation_tool.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools.promoted import graph as G          # noqa: E402
from longrun.agent import architect as arch          # noqa: E402
from longrun.agent import agents as agents_mod        # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


# ---- A) the marker on every subtool ----------------------------------------
origins = {k: (v or {}).get("_origin") for k, v in G.TOOL_SCHEMAS.items()}
check("A1 every graph subtool declares _origin=delegation",
      set(origins.values()) == {"delegation"}, origins)
check("A2 all eight subtools are present", len(G.TOOL_SCHEMAS) == 8, sorted(G.TOOL_SCHEMAS))

# ---- B) the gate it resolves to --------------------------------------------
check("B1 delegation is NOT the exclusive dual-permission gate",
      set(origins.values()) != {"exclusive"}, origins)

# ---- C/D) the org-chart rule itself ----------------------------------------
try:
    rows = list(agents_mod.REGISTRY.list())
    ids = [r if isinstance(r, str) else (r or {}).get("id") for r in rows]
    ids = [i for i in ids if i]
    leaf = next((i for i in ids if not agents_mod.REGISTRY.reports_of(i)), None)
    # A coordinator is whoever HAS reports; the Architect always does (A59/A60/A61
    # report to it), so fall back to it rather than failing when the scan finds none.
    boss = next((i for i in ids if agents_mod.REGISTRY.reports_of(i)), None)
    if not boss and agents_mod.REGISTRY.reports_of("A1"):
        boss = "A1"
    if leaf:
        ok_leaf, why = arch.check_delegation("job.create", leaf)
        check("C1 a leaf agent is REFUSED (no reports)", not ok_leaf, why)
    else:
        check("C1 a leaf agent is REFUSED (no reports)", False, "no leaf found to test")
    if boss:
        ok_boss, why_b = arch.check_delegation("job.create", boss)
        check("D1 a coordinator is ALLOWED", bool(ok_boss), why_b)
    else:
        check("D1 a coordinator is ALLOWED", False, "no coordinator found to test")
except Exception as e:  # noqa: BLE001
    check("C1/D1 the gate could be exercised", False, e)

# ---- E) the panel's origin key ----------------------------------------------
wired = set()
try:
    panel = os.path.join(REPO, "webui", "assets", "app", "16-tools-panels.js")
    with open(panel, encoding="utf-8") as f:
        wired = {line for line in f if '"delegation"' in line}
except OSError:
    wired = set()
check("E1 the panel HAS a delegation origin section", bool(wired), len(wired))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
