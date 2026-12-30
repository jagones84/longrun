#!/usr/bin/env python3
"""9080f715761d — a job whose coordinator is NOT one of its workers is scrubbed too.

Measured 2026-12-30 after the operator deleted 15 no-team sessions: `forge.py
refcheck audit` reported verdict=defects with THREE `dangling-job-coordinator`
findings (J1, J2, J3 all naming coordinator A6). Root cause: `JOBS.scrub_agent
(aid)` only touches `coordinator` INSIDE the `if aid and aid in (j.get("agents")
or [])` guard, so a job whose coordinator is not also listed as a worker is
skipped entirely — the job board keeps a pointer to a deleted agent and no
dispatch surface can ever complete it.

What this pins:
  A  a job with coordinator=X and agents=[] (X not a worker) → after
     scrub_agent(X) NO field of the record equals X, the job id is returned in
     `changed` and the store really was re-written;
  B  a job with coordinator=X and X also in agents keeps the existing
     agents-filtering behaviour (id removed, coordinator re-pointed to the
     first remaining worker);
  C  a job whose coordinator is X with OTHER workers left is re-pointed to
     that first remaining worker (the exact J1/J2/J3 shape with a residual
     worker);
  D  the reference-integrity audit (`harness/checks/reference_integrity`)
     reports NO `dangling-job-coordinator` for the scrubbed store;
  E  a job that never named X is left untouched.

Deterministic: no model, no network, no server.
Run: python3 tests/acceptance/9080f715761d_*.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")

# Isolate the data home BEFORE any app import.
TMP = tempfile.mkdtemp(prefix="lr-scrub-coord-")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(TMP, "jobs.json")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
os.environ["LONGRUN_TEAMS_FILE"] = os.path.join(TMP, "teams.json")
os.environ["LONGRUN_ROLES_DIR"] = os.path.join(TMP, "roles")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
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


from longrun.orchestrate import jobs as jobs_mod  # noqa: E402
from longrun.harness.checks import reference_integrity as ri  # noqa: E402

JOBS = jobs_mod.JOBS
DEAD = "A996"          # the deleted agent (present in agents but NOT a worker)
OTHER = "A997"         # a live worker that survives the scrub
KEEP = "A998"          # an agent unrelated to the dead one


def _seed(record):
    """Write one job record straight into the store (bypassing create();
    create() refuses an empty `agents` list, which is exactly the J1/J2/J3
    shape this defect is about)."""
    d = jobs_mod._load()
    d["jobs"][record["id"]] = record
    jobs_mod._save(d)


def _job(jid, coordinator, agents):
    return {"id": jid, "n": int(jid[1:]), "aim": "seed %s" % jid,
            "mode": "coordinator", "coordinator": coordinator,
            "agents": list(agents), "deps": {}, "blocked_by": [],
            "labels": [], "priority": 0, "comments": [], "runs": [],
            "subjobs": {}, "status": "created"}


def _mentions(job, aid):
    """Every field of the record that still names `aid`."""
    hits = []
    for k, v in (job or {}).items():
        if v == aid:
            hits.append(k)
        elif isinstance(v, list) and aid in v:
            hits.append(k)
        elif isinstance(v, str) and aid in v.split():
            hits.append(k)
    return hits


# ── A · coordinator is NOT a worker: the exact J1/J2/J3 shape ───────────────
_seed(_job("J1", DEAD, []))
changed = JOBS.scrub_agent(DEAD)
j1 = JOBS.get("J1") or {}
check("A1 the orphan-coordinator job is reported as changed", "J1" in changed, str(changed))
check("A2 no field of the job still equals the deleted agent",
      not _mentions(j1, DEAD), str(_mentions(j1, DEAD)))
check("A3 its coordinator is cleared (no workers to re-point at)",
      j1.get("coordinator") is None, str(j1.get("coordinator")))
check("A4 an empty agents list stays empty",
      (j1.get("agents") or []) == [], str(j1.get("agents")))

# ── B · coordinator IS a worker: existing agents-filtering is unchanged ─────
_seed(_job("J2", DEAD, [DEAD, OTHER]))
changed = JOBS.scrub_agent(DEAD)
j2 = JOBS.get("J2") or {}
check("B1 the job is reported as changed", "J2" in changed, str(changed))
check("B2 the dead agent is filtered out of agents",
      j2.get("agents") == [OTHER], str(j2.get("agents")))
check("B3 the coordinator is re-pointed at the first remaining worker",
      j2.get("coordinator") == OTHER, str(j2.get("coordinator")))
check("B4 no field still equals the deleted agent",
      not _mentions(j2, DEAD), str(_mentions(j2, DEAD)))

# ── C · coordinator is the dead agent with a residual worker ────────────────
_seed(_job("J3", DEAD, [OTHER]))
changed = JOBS.scrub_agent(DEAD)
j3 = JOBS.get("J3") or {}
check("C1 the job is reported as changed", "J3" in changed, str(changed))
check("C2 the surviving worker is kept untouched",
      j3.get("agents") == [OTHER], str(j3.get("agents")))
check("C3 the coordinator is re-pointed at the surviving worker",
      j3.get("coordinator") == OTHER, str(j3.get("coordinator")))

# ── D · the audit no longer names a dangling job coordinator ────────────────
_seed(_job("J4", KEEP, [KEEP, OTHER]))
src = {"agents": [{"id": OTHER}, {"id": KEEP}],
       "jobs": JOBS.list().get("jobs", []),
       "teams": []}
out = ri.audit(src)
kinds = sorted({f["kind"] for f in out["findings"]})
check("D1 no dangling-job-coordinator survives the scrub",
      "dangling-job-coordinator" not in kinds, str(kinds))
check("D2 the scrubbed store audits clean", out["verdict"] == "clean",
      str(out["findings"]))

# ── E · an unrelated job is left alone ──────────────────────────────────────
before = JOBS.get("J4")
changed = JOBS.scrub_agent(DEAD)
j4 = JOBS.get("J4") or {}
check("E1 a job that never named the agent is not reported",
      "J4" not in changed, str(changed))
check("E2 it is byte-identical after the scrub",
      j4.get("coordinator") == before.get("coordinator")
      and j4.get("agents") == before.get("agents"),
      "%s / %s" % (j4.get("coordinator"), j4.get("agents")))

# ── F · the changed list is empty when nothing references the agent ─────────
check("F1 scrubbing an unknown agent changes nothing",
      JOBS.scrub_agent("A000") == [], str(JOBS.scrub_agent("A000")))

print("\n%d/%d checks passed" % (len(CHECKS) - len(FAILED), len(CHECKS)))
if FAILED:
    print("FAILED: " + ", ".join(FAILED))
    sys.exit(1)
