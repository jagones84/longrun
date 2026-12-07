#!/usr/bin/env python3
"""8b66b8065004 — a failure in a job's OWN run body must still sweep and report.

The variant of BUG-13 inside `_run`. `_run` is a DETACHED thread; when its body
raised, the `except` handler recorded `status: error` with `self._update(...)` and
then called `wake()` (release dependents), `_report_jobs`, `_notify`. But that
handler's OWN write was unguarded: if the write raised too (the same store failure
that broke the body), the exception escaped `_run`, the thread died, and
`wake()` / `_report_jobs` / `_notify` never ran — the job stayed `running` and
every dependent stayed blocked until the next restart's reconcile.

Fix: the handler records the failure best effort, then ALWAYS sweeps and reports.
Deterministic: temp stores, `_live_sessions` made to raise, the verdict write made
to fail, the sweep/report/notify call sites counted. No model, no server.
Run: python3 tests/acceptance/8b66b8065004_run_body_failure_still_sweeps.py
"""

import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1435-")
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
from longrun.orchestrate import jobs as JM  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


AID = AG.REGISTRY.designate("s-8b66b8065004", name="Worker1435")["agent"]["id"]

_r = JM.JOBS.create(aim="8b66b8065004 run-body failure", coordinator=AID, agents=[AID], mode="run")
JID = (_r.get("job") or {}).get("id")

calls = {"wake": 0, "notify": 0, "report": []}

_real_live = JM.JOBS._live_sessions
_real_update = JM.JOBS._update
_real_wake = JM.JOBS.wake
_real_notify = JM.JOBS._notify
_real_report = JM._report_jobs


def _boom_live(job):
    raise RuntimeError("simulated run-body failure")


fired = {"n": 0}


def _fail_on_error_write(jid, fn):
    """Fail ONLY the handler's own verdict write (the one that sets `status: error`)."""
    probe = {}
    try:
        fn(probe)
    except Exception:  # noqa: BLE001
        pass
    if probe.get("status") == "error":
        fired["n"] += 1
        raise OSError("simulated store failure on the verdict write")
    return _real_update(jid, fn)


JM.JOBS._live_sessions = _boom_live
JM.JOBS._update = _fail_on_error_write
JM.JOBS.wake = lambda *a, **k: calls.__setitem__("wake", calls["wake"] + 1)
JM.JOBS._notify = lambda *a, **k: calls.__setitem__("notify", calls["notify"] + 1)
JM._report_jobs = lambda ok, msg="": calls["report"].append((ok, msg))

raised = None
try:
    JM.JOBS._run(JID)
except Exception as e:  # noqa: BLE001 — pre-fix the thread body propagates
    raised = e
finally:
    JM.JOBS._live_sessions = _real_live
    JM.JOBS._update = _real_update
    JM.JOBS.wake = _real_wake
    JM.JOBS._notify = _real_notify
    JM._report_jobs = _real_report

check("A0 the simulated verdict-write failure actually fired", fired["n"] >= 1, fired["n"])
check("A1 a failing verdict write does NOT escape the detached run thread",
      raised is None, repr(raised))
check("A2 the dependents are still swept (wake ran)", calls["wake"] >= 1, calls["wake"])
check("A3 the assigner is still notified", calls["notify"] >= 1, calls["notify"])
check("A4 the failure is still reported to the health board",
      bool(calls["report"]) and calls["report"][0][0] is False, calls["report"])

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
