#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (`job.create` honours an EXPLICIT worker list (no forced team expansion).) — pins wording/structure/call-shape in agent; drift reddens it with the behaviour intact
"""bd9e22388aa4 — `job.create` honours an EXPLICIT worker list (no forced team expansion).

Operator (A54 live finding): *"la lista agents viene ignorata, il roster è sempre
il sottoalbero del coordinatore (agents=["A52"] → 5 worker)."* The `job.create`
TOOL unconditionally unioned the coordinator's ORG SUBTREE into the workers, so an
explicit `agents:["A50"]` could never NARROW — a "job for one worker" billed the
whole subtree (A54 measured ~2M tokens for three one-line probes).

Contract now pinned:
  * a job that NAMES workers runs EXACTLY those workers (no expansion) — the same
    precision the CLI/API path has, and Paperclip's single-assignee model
    (paperclip doc/TASKS.md §Assignees: multi-agent work = one sub-issue per agent);
  * a job that names NO workers still derives the coordinator's org team (panel
    parity — the Jobs panel sends only `assignee`), unchanged;
  * `deps` / `blocked_by` / scope keep working with an explicit list.

Deterministic: temp stores, no model, no server, no network.
Run: python3 tests/acceptance/bd9e22388aa4_job_create_explicit_workers.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1478-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(TMP, "jobs.json")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_GRAPH_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import agents as AG      # noqa: E402
from longrun.agent import architect as LRA  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# ---- the org chart: lead -> sub -> worker, plus an outside agent ------------
reg = AG.REGISTRY
LEAD = reg.designate("s-lead", name="Lead")["agent"]["id"]
SUB = reg.designate("s-sub", name="Sub", reports_to="s-lead")["agent"]["id"]
WORKER = reg.designate("s-worker", name="Worker", reports_to="s-sub")["agent"]["id"]
OTHER = reg.designate("s-other", name="Other")["agent"]["id"]


def _create(caller, args):
    return LRA.execute("job.create", args, run_id=caller)


def _agents(res):
    return list((res.get("job") or {}).get("agents") or [])


# ---- A) an explicit list runs EXACTLY those workers -------------------------
_r = _create("s-lead", {"aim": "one worker", "agents": [WORKER]})
check("A1 explicit workers are honoured, NOT expanded to the team",
      _r.get("ok") is True and _agents(_r) == [WORKER], (_r.get("error"), _agents(_r)))
check("A2 the one-worker job does not silently include the coordinator/lead",
      LEAD not in _agents(_r) and SUB not in _agents(_r), _agents(_r))

# a two-worker explicit list is honoured verbatim too
_r2 = _create("s-sub", {"aim": "two workers", "agents": [SUB, WORKER]})
check("A3 a two-worker explicit list is honoured verbatim",
      _r2.get("ok") is True and sorted(_agents(_r2)) == sorted([SUB, WORKER]),
      (_r2.get("error"), _agents(_r2)))

# naming ONLY the coordinator as a worker is honoured (no expansion)
_r3 = _create("s-lead", {"aim": "just the sub", "coordinator": SUB, "agents": [SUB]})
check("A4 naming only the coordinator does not expand to its team",
      _r3.get("ok") is True and _agents(_r3) == [SUB], (_r3.get("error"), _agents(_r3)))

# ---- B) NO workers → still derive the coordinator's org team ----------------
_r4 = _create("s-lead", {"aim": "whole team"})
check("B1 no workers named → the coordinator's whole org subtree runs",
      _r4.get("ok") is True and sorted(_agents(_r4)) == sorted([LEAD, SUB, WORKER]),
      (_r4.get("error"), _agents(_r4)))
_r5 = _create("s-sub", {"aim": "sub team"})
check("B2 a deeper coordinator derives ITS subtree",
      _r5.get("ok") is True and sorted(_agents(_r5)) == sorted([SUB, WORKER]),
      (_r5.get("error"), _agents(_r5)))

# ---- C) deps / scope still work with an explicit list -----------------------
_r6 = _create("s-lead", {"aim": "order the worker steps", "agents": [SUB, WORKER],
                         "deps": {WORKER: [SUB]}})
check("C1 deps flow with an explicit worker list",
      _r6.get("ok") is True and (_r6.get("job") or {}).get("deps") == {WORKER: [SUB]},
      (_r6.get("error"), (_r6.get("job") or {}).get("deps")))
_r7 = _create("s-lead", {"aim": "poach an agent from another team", "agents": [OTHER]})
check("C2 an agent outside the subtree is still REFUSED (scope unchanged)",
      _r7.get("ok") is False and _r7.get("permission_denied") is True, _r7.get("error"))

# ---- D) the published contract says so (schema + prompt + source) ----------
_schema = (LRA.TOOL_SCHEMAS.get("job.create") or {}).get("description", "")
check("D1 the schema says an explicit list runs exactly those workers",
      "EXACTLY those workers" in _schema and "coordinator's org team" in _schema, _schema[:120])
_src = open(os.path.join(REPO, "src", "longrun", "agent", "architect.py"), encoding="utf-8").read()
check("D2 the expansion is guarded by `not workers` (the ONE shared helper stays)",
      "if coordinator and not workers:" in _src and "jobs_mod.org_agents(coordinator)" in _src)

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
