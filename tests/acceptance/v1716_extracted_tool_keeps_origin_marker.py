#!/usr/bin/env python3
"""v1716 — an extracted Matrix/promoted tool KEEPS the `_origin` its schema declares.

Measured 2026-12-07 on `graph.start` (promoted to Nucleous in 40352f7f): the file's
schema declares `_origin: "delegation"` (d0b0aa15), but `tool_spec` answered
`origin: nucleous` — the tool landed in the panel's "Built-in" section and was offered
to every session. Root cause: `_extract_module_subtools` rebuilds the schema field by
field and DROPPED the marker, while `tool_spec` reads the marker FROM the schema
(registry.py:3366-3367). The gate the author declared never existed at runtime.

Contract:
  A the extractor copies `_origin` from the source schema into the extracted schema
  B a promoted tool whose schema declares `delegation` reports origin=delegation
  C a tool WITHOUT the marker still reports its lane origin (no regression)
  D the runtime gate follows the marker: a leaf is refused, a coordinator allowed

Deterministic and offline.
Run: python3 tests/acceptance/v1716_extracted_tool_keeps_origin_marker.py
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
TMP = tempfile.mkdtemp(prefix="sf-v1716-")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


from longrun.core import matrix as M       # noqa: E402
from longrun.tools import registry as R    # noqa: E402

# ---- A) the extractor carries the marker ------------------------------------
class _Mod:
    TOOL_SCHEMAS = {
        "probe.delegated": {
            "description": "probe with a marker",
            "type": "object",
            "properties": {},
            "required": [],
            "approval": "auto",
            "_origin": "delegation",
        },
        "probe.plain": {
            "description": "probe without a marker",
            "type": "object",
            "properties": {},
            "required": [],
            "approval": "auto",
        },
    }

    @staticmethod
    def execute(args, run_id=None, subtool=None):
        return {"ok": True}


out = M._extract_module_subtools("probe", _Mod, "/tmp/probe.py", origin="nucleous")
check("A1 the marker survives extraction",
      (out.get("probe.delegated") or {}).get("schema", {}).get("_origin") == "delegation",
      out.get("probe.delegated", {}).get("schema"))
check("A2 a schema without a marker carries None (no invention)",
      (out.get("probe.plain") or {}).get("schema", {}).get("_origin") is None,
      out.get("probe.plain", {}).get("schema"))

# ---- B) the runtime reports the declared origin -----------------------------
spec = R.tool_spec("graph.start")
check("B1 graph.start reports origin=delegation (was nucleous)",
      spec.get("origin") == "delegation", spec.get("origin"))

# ---- C) no regression: a markerless extracted tool stays its lane origin ----
check("C1 a tool without a marker is not misclassified",
      R.tool_spec("grep.search").get("origin") in ("matrix", "nucleous"),
      R.tool_spec("grep.search").get("origin"))

# ---- D) the gate follows the marker ----------------------------------------
try:
    from longrun.agent import architect as A
    ok_leaf, why_leaf = A.check_delegation("graph.start", "A55")   # Builder: no reports
    check("D1 a LEAF is refused by the delegation gate", not ok_leaf, why_leaf)
    ok_coord, why_coord = A.check_delegation("graph.start", "architect")  # Architect: whole org
    check("D2 a COORDINATOR is allowed", ok_coord, why_coord)
except Exception as e:  # noqa: BLE001
    check("D the gate check ran", False, e)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
