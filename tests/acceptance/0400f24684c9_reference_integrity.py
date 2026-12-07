#!/usr/bin/env python3
"""0400f24684c9 — reference integrity: a job/team reference to a missing agent is reported.

Topic: the IIT-vs-harness report
(`Reserach/data/AI/Consciousness_Theory/reports/2026-11-30_iit-agent-harness.md`),
whose engineering reach is *coherence* — one truth per fact, a contradiction
SURFACED rather than tolerated. The harness's orchestration layers point at agents
by id and FILTER a deleted id silently (`orchestrate/jobs.scrub_agent`, the teams
delete path), and `jobs.create` accepts any id, so a dangling reference is possible;
the graph census cannot see it (it node-ifies every member so the membership edge
"has no orphan"). This is the check that can.

What this pins:

  A  the pure audit — `harness/checks/reference_integrity.audit` names a dangling
     job worker, a dangling job coordinator and a dangling team member, stays silent
     when every reference resolves, caps its findings and gives each a locator;
  B  the live seam — `harness/graph_topology.sources` returns the three registries
     fail-open, and the audit accepts its shape;
  C  the wiring — `forge.py` owns the group (`refcheck report|audit`) and its
     handler, and the checker is reachable from the CLI alone.

Deterministic: no model, no network, no server.
Run: python3 tests/acceptance/0400f24684c9_reference_integrity.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")

# Isolate the data home BEFORE any app import (the live seam reads the stores).
TMP = tempfile.mkdtemp(prefix="sf-v1336-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_JOBS"] = os.path.join(TMP, "jobs.json")
os.environ["LONGRUN_OPTIMIZER"] = "0"
if SRC not in sys.path:
    sys.path.insert(0, SRC)

FAILED = []
CHECKS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" — %s" % (detail,)) if detail else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


# ── A · the pure audit ──────────────────────────────────────────────────────
from longrun.harness.checks import reference_integrity as ri  # noqa: E402

check("A1 the checker declares its format", ri.FORMAT == "longrun-reference-integrity/1", ri.FORMAT)

resolved = {"agents": [{"id": "A1"}, {"id": "A2"}],
            "jobs": [{"id": "J1", "agents": ["A1", "A2"], "coordinator": "A1"}],
            "teams": [{"id": "T1", "members": ["A2"]}]}
out = ri.audit(resolved)
check("A2 every reference resolving is clean",
      out["format"] == ri.FORMAT and out["findings"] == [] and out["verdict"] == "clean", out)

dangling = {"agents": [{"id": "A1"}],
            "jobs": [{"id": "J1", "agents": ["A1", "A9"], "coordinator": "A8"}],
            "teams": [{"id": "T1", "members": ["A1", "A7"]}]}
out = ri.audit(dangling)
kinds = sorted({f["kind"] for f in out["findings"]})
check("A3 the dangling job worker is named", "dangling-job-worker" in kinds, kinds)
check("A4 the dangling job coordinator is named", "dangling-job-coordinator" in kinds, kinds)
check("A5 the dangling team member is named", "dangling-team-member" in kinds, kinds)
check("A6 only the three dangling refs are reported", len(out["findings"]) == 3, out["findings"])
check("A7 every finding carries a locator",
      all(f.get("kind") and f.get("owner") and f.get("ref") and f.get("detail")
          for f in out["findings"]), out["findings"])
check("A8 the verdict is defects", out["verdict"] == "defects", out["verdict"])

# a job whose worker AND coordinator both resolve yields no finding for that job
one = ri.audit({"agents": [{"id": "A1"}],
                "jobs": [{"id": "J1", "agents": ["A1"], "coordinator": "A1"}], "teams": []})
check("A9 a fully resolved job is silent", one["findings"] == [], one["findings"])

# a missing key is treated as empty, never a crash
check("A10 an empty payload is clean",
      ri.audit({})["verdict"] == "clean" and ri.audit(None)["verdict"] == "clean")
check("A11 a malformed roster row / team is tolerated",
      ri.audit({"agents": [{"id": "A1"}, None, "x"], "jobs": [], "teams": [None]})["verdict"] == "clean")

big = {"agents": [], "jobs": [{"id": "J%d" % i, "agents": ["A1"]} for i in range(ri.MAX_FINDINGS + 50)],
       "teams": []}
check("A12 findings are capped",
      len(ri.audit(big)["findings"]) == ri.MAX_FINDINGS, len(ri.audit(big)["findings"]))

# ── B · the live seam ───────────────────────────────────────────────────────
from longrun.harness import graph_topology as gt  # noqa: E402

src = gt.sources()
check("B1 sources exposes the three registries",
      set(src) == {"agents", "jobs", "teams"}, list(src))
check("B2 sources is fail-open (empty stores, no raise)",
      all(isinstance(v, list) for v in src.values()), src)
check("B3 the audit accepts the live sources shape",
      ri.audit(src)["verdict"] in ("clean", "defects"), ri.audit(src)["verdict"])
check("B4 census still reads the same three stores",
      gt.census()["format"] == gt.FORMAT and "graphs" in gt.census(), list(gt.census()))

# ── C · the wiring (read-only source pins) ──────────────────────────────────
with open(os.path.join(SRC, "longrun", "core", "forge.py"), encoding="utf-8") as fh:
    forge = fh.read()
check("C1 forge owns the group", 'add_parser("refcheck")' in forge)
check("C2 forge owns the handler", "def cmd_refcheck(" in forge)
check("C3 the handler is listed as a round checker", "Round 174" in forge)
check("C4 the handler imports the checker",
      "from longrun.harness.checks import reference_integrity" in forge)
check("C5 the handler reads the LIVE seam, not the stores",
      "_gt.sources()" in forge)

print("\n%d/%d checks passed" % (len(CHECKS) - len(FAILED), len(CHECKS)))
if FAILED:
    print("FAILED: " + ", ".join(FAILED))
    sys.exit(1)
