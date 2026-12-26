#!/usr/bin/env python3
"""Autodebug 20261225-0917 — `job.create` with no resolvable workers returns an
ACTIONABLE error instead of a bare refusal the model retries 4x.

The failed_repeat cap stopped a turn: the model kept re-issuing
`job.create` and got the same bare error
"at least one worker agent required in 'agents' (or a coordinator with
reports in the org chart)" — which names no next step. A leaf/plain caller
with no `agents` and no coordinator-with-reports has nothing different to
try, so it retries verbatim until the cap kills the turn.

Contract now pinned:
  * the error KEEPS its leading phrase (existing pins grep it);
  * it additionally names the coordinator/caller that yielded no workers,
    `agent.list` (discover A-ids) and `subagent` (single-child exit);
  * an explicit worker list still works unchanged.

Deterministic: temp stores, no model, no server, no network.
Run: python3 tests/acceptance/d32eade3d323_autodebug_job_create_no_workers_error_is_actionable.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="autodebug-job-create-")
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


reg = AG.REGISTRY
LEAD = reg.designate("s-lead", name="Lead")["agent"]["id"]
LEAF = reg.designate("s-leaf", name="Leaf", reports_to="s-lead")["agent"]["id"]

# leaf caller, no agents, no coordinator -> coordinator defaults to the leaf,
# whose subtree yields no workers
_r = LRA.execute("job.create", {"aim": "do a thing"}, run_id="s-leaf")
_err = _r.get("error") or ""
check("A1 no-workers job.create is refused", _r.get("ok") is False, _r)
check("A2 error keeps its leading phrase (pins grep it)",
      _err.startswith("at least one worker agent required"), _err)
check("A3 error names agent.list discovery", "agent.list" in _err, _err)
check("A4 error names the subagent exit", "subagent" in _err, _err)
check("A5 error names who yielded no workers",
      LEAF in _err or "s-leaf" in _err or "Leaf" in _err, _err)

# regression: an explicit worker still works
_r2 = LRA.execute("job.create", {"aim": "do a thing", "agents": [LEAF]}, run_id="s-lead")
check("B1 explicit worker still creates the job", _r2.get("ok") is True, _r2.get("error"))

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
