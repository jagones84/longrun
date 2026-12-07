#!/usr/bin/env python3
"""dfc54baf70d1 — a promoted graph tool dispatches through the exclusive gate.

Measured live 2026-12-07: after `matrix.promote_to_nucleous` moved `graph.*` into
`src/longrun/tools/promoted/graph.py`, calling `graph.status` answered
`unknown exclusive tool 'graph.status'` (exit 127). Cause: the promoted schema
carries a gated `_origin`, so `tools.execute` routed it to `_gated_tool` ->
`architect.execute` -> `_SUBTOOL_MAP`, a hand-written map that only knows `agent.*`,
`job.*`, `team.*`, … The gate ran; the HANDLER was missing — and the registry kept
advertising a tool it could not run.

Contract:
  A a promoted tool whose name is NOT in the Architect's map still executes
  B the gate still runs (a caller without Architect permission is refused)
  C a genuinely unknown tool still answers exit 127 (no silent fallback)
  D the Architect's own map is untouched (no regression on the hand-written tools)

Deterministic and offline.
Run: python3 tests/acceptance/dfc54baf70d1_promoted_tool_dispatch.py
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
TMP = tempfile.mkdtemp(prefix="sf-promoted-gate-")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import tools as T          # noqa: E402
from longrun.core import matrix as M          # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


# ---- A) a promoted tool executes through the gated path ---------------------
check("A1 the promoted graph tool is discovered",
      "graph.status" in M.discover_promoted_tools())
res = T.execute("graph.status", {}, run_id="architect")
check("A2 graph.status executes (not 'unknown exclusive tool')",
      res.get("ok") and res.get("exit_code", 1) != 127, res)
check("A3 the answer comes from the promoted backend",
      res.get("backend") == "host" or res.get("origin") == "nucleous", res)

# ---- B) the gate still guards it -------------------------------------------
denied = T.execute("graph.plan", {"nodes": [{"id": "a", "job": "x"}]},
                   run_id="nobody-9999")
check("B1 an unprivileged caller is refused by the gate",
      not denied.get("ok") and denied.get("exit_code") == 126, denied)

# ---- C) a genuinely unknown tool still fails loudly ------------------------
miss = T.execute("no.such_tool", {}, run_id="architect")
check("C1 an unknown tool still answers 127", miss.get("exit_code") == 127, miss)

# ---- D) the hand-written map is untouched ----------------------------------
ok_job = T.execute("job.list", {}, run_id="architect")
check("D1 job.list still works (no regression)", ok_job.get("ok"), ok_job)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
