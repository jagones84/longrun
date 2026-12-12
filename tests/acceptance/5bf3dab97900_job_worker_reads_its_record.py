#!/usr/bin/env python3
"""5bf3dab97900 — a job worker must actually START: `_one_impl` read an unbound `job`.

MEASURED 2026-12-12 in `src/longrun/orchestrate/jobs.py`:

  2393:  _by_rec = _agmod.REGISTRY.resolve(job.get("assigned_by") or "")   # inside try
  2403:  % (..., (job or {}).get("assigned_by"), ...)                      # OUTSIDE try

`job` is NOT a parameter of `_one_impl(jid, aid, sid, msg, model, sub_id, sender)`
and nothing in the module binds it: it is a free variable resolved in the module
scope, where no `job` exists (`__code__.co_names` carries it, `__globals__` does
not). Line 2393 was harmless only because it sits inside the
`except Exception: _parent_ev = None` guard — the bridge silently never built. The
`_bridge_trace` call at 2401 has NO guard: `NameError: name 'job' is not defined`
escaped `_one_impl`, and `_one` (the BUG-13 guard, jobs.py:2338) turned it into

    runs[aid] = {"state": "failed", "error": "worker <aid> never finished: name 'job' is not defined"}

So EVERY delegated job worker died before running a single turn, and the job
closed `partial` — the bridge feature added in df459ec9 could never have worked.

Contract pinned here:
  A  a worker turn REACHES `_run_agent` instead of dying on a NameError (the repro)
  B  the run row lands `done`, not `failed`
  C  `_one_impl` binds no free `job`: it reads its OWN record
  D  the record is really READ — `assigned_by` reaches `REGISTRY.resolve` (so the
     fix cannot be "delete the feature")

Deterministic and offline: temp LONGRUN_* dirs, stubbed store, no model, no server.
Run: python3 tests/acceptance/5bf3dab97900_job_worker_reads_its_record.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-5bf3dab-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_SUBAGENT_DIR"] = os.path.join(TMP, "subagents")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(TMP, "jobs.json")
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_GRAPH_DIR"], exist_ok=True)

sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.orchestrate import jobs as J  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


# ---- C) the bug in one line: a free `job`, not a local ----------------------
fn = J.JobRegistry._one_impl
FREE = ("job" in fn.__code__.co_names) and ("job" not in fn.__code__.co_varnames)
check("C1 _one_impl binds no free `job` (co_names, not a local)", not FREE,
      "_one_impl reads the module-global `job`, which does not exist: %r%s"
      % (fn.__code__.co_names, fn.__code__.co_filename))


# ---- A/B/D) run one worker against a stubbed store -------------------------
class _Probe(J.JobRegistry):
    """A JobRegistry whose store is in memory, so the worker body can be driven."""

    RECORD = {"id": "J-TEST", "assigned_by": "qa-tester",
              "runs": {}, "subjobs": {}, "status": "running"}

    def __init__(self):
        self.rows = []
        self.agent_calls = []

    def get(self, jid):  # the record _one_impl is supposed to read
        return dict(self.RECORD)

    def _update(self, jid, fn):
        d = {"runs": {}, "subjobs": {}}
        fn(d)
        self.rows.append(d)
        return d

    def _sub_update(self, jid, sub_id, patch):
        return None

    def _log_escalation(self, *a, **k):
        return None

    def _run_agent(self, sid, cur, **kw):
        self.agent_calls.append({"sid": sid, "msg": cur, "kw": kw})
        return "did the work\nSTATUS: DONE"


resolved = []
from longrun.agent import agents as _agmod  # noqa: E402

_REAL_RESOLVE = _agmod.REGISTRY.resolve


def _spy_resolve(ref):
    resolved.append(ref)
    return {}          # no session => the parent bridge stays None (no HTTP here)


_agmod.REGISTRY.resolve = _spy_resolve
J._bridge_trace = lambda line: None      # keep the run side-effect free
try:
    probe = _Probe()
    raised = None
    try:
        probe._one_impl("J-TEST", "Architect", "S-COORD", "do the work", "test-model")
    except Exception as e:  # noqa: BLE001 — the repro IS the exception
        raised = "%s: %s" % (type(e).__name__, e)
finally:
    _agmod.REGISTRY.resolve = _REAL_RESOLVE

check("A1 the worker turn reaches _run_agent (no NameError escaping)",
      raised is None and len(probe.agent_calls) == 1,
      raised or "_run_agent calls=%d" % len(probe.agent_calls))

states = [r["runs"].get("Architect", {}).get("state") for r in probe.rows
          if isinstance(r.get("runs"), dict) and r["runs"].get("Architect")]
check("B1 the run row lands `done`, never `failed`",
      bool(states) and states[-1] == "done",
      "run states seen: %r" % (states,))

check("D1 the job record is READ: assigned_by reaches REGISTRY.resolve",
      "qa-tester" in resolved, "resolve() saw: %r" % (resolved,))

failed = [i for i, ok in enumerate(RESULTS) if not ok]
print("\n%d/%d checks passed" % (len(RESULTS) - len(failed), len(RESULTS)))
sys.exit(1 if failed else 0)
