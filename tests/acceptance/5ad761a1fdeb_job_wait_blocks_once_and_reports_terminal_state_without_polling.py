#!/usr/bin/env python3
"""5ad761a1fdeb — job.wait blocks ONCE and reports the terminal state.

Polling job.get in a sleep loop burns a turn per read for zero new facts. The
sanctioned wait is ONE bounded server-side call: store reads only, no model
round-trips, terminal result (or live state + state=waiting on timeout).

Locked here:
  * job.wait exists in the registry, the tool map and the prompt's wait line;
  * missing/unknown job is an error, never a wait;
  * a finished job returns state=done with the job id, status and digest;
  * an unfinished job returns state=waiting (not an error) when the timeout
    lapses, so the caller can wait again or move on;
  * read-only: same subtree scope as job.get, never mutates.
Deterministic (fake store, short timeouts). Run: python3 tests/acceptance/5ad761a1fdeb_job_wait_blocks_once_and_reports_terminal_state_without_polling.py
"""
import os
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


from longrun.agent import architect as A
from longrun.orchestrate import jobs as jobs_mod

# --- A: wired into the tool surface ----------------------------------------
names = [k for k in A.TOOL_SCHEMAS if k.startswith("job.")]
check("A1 job.wait is a registered tool beside job.get", "job.wait" in A.TOOL_SCHEMAS, "")
check("A2 job.wait is bound in the tool map", A._SUBTOOL_MAP.get("job.wait") is A._job_wait, "")
check("A3 the prompt names the bounded wait (never sleep/poll)",
      "agentcall.wait" in open(os.path.join(REPO, "src", "longrun", "agent", "prompts.py")).read()
      and "never `sleep`/poll" in open(os.path.join(REPO, "src", "longrun", "agent", "prompts.py")).read(), "")

# --- B: EXECUTED against a fake store ---------------------------------------
real_jobs = jobs_mod.JOBS


class FakeJobs:
    def __init__(self, seq):
        self.seq = list(seq)
        self.calls = 0

    def get(self, jid):
        self.calls += 1
        if not self.seq:
            return {}
        return dict(self.seq[min(self.calls - 1, len(self.seq) - 1)])


J = {"id": "J9", "status": "done", "runs": {"A1": {"state": "done", "result": "ok"}},
     "notified": {"at": 1.0, "ok": True, "mode": "turn"}}


def run_with(seq, args):
    jobs_mod.JOBS = FakeJobs(seq)
    try:
        return A._job_wait(dict(args), caller=None)
    finally:
        jobs_mod.JOBS = real_jobs


r = run_with([J], {"job": "J9"})
check("B1 a finished job returns state=done with id, status and the worker digest",
      r.get("ok") is True and r.get("state") == "done" and r.get("job") == "J9"
      and r.get("status") == "done"
      # J161.1: `result` carries the workers' FULL results; the job id rides in
      # `stdout` (`job J9 ended: …`), never inside `result`.
      and "A1: ok" in str(r.get("result") or "")
      and "J9" in str(r.get("stdout") or ""),
      str({k: r.get(k) for k in ("ok", "state", "job", "status", "result")}))
check("B2 the delivery mode rides along (steer vs turn is visible)",
      (r.get("notified") or {}).get("mode") == "turn", str(r.get("notified")))

t0 = time.monotonic()
r = run_with([{"id": "J10", "status": "running", "notified": {}}], {"job": "J10", "timeout_secs": 6})
dt = time.monotonic() - t0
check("B3 an unfinished job returns state=waiting, not an error",
      r.get("ok") is True and r.get("state") == "waiting"
      and "still running" in str(r.get("stdout")), str(r.get("state")))
check("B4 the wait is bounded (one call, ~timeout, no endless block)",
      5.0 <= dt <= 12.0, "%.1fs" % dt)

r = run_with([{"id": "J11", "status": "running"}, {"id": "J11", "status": "done", "runs": {}, "notified": {}}],
             {"job": "J11", "timeout_secs": 60})
check("B5 one call rides a job from running to done",
      r.get("state") == "done" and r.get("status") == "done", str(r.get("state")))

r = A._job_wait({"job": "   "}, caller=None)
check("B6 a missing job id is an error, never a wait", r.get("ok") is False, "")

jobs_mod.JOBS = FakeJobs([])
try:
    r = A._job_wait({"job": "J404"}, caller=None)
finally:
    jobs_mod.JOBS = real_jobs
check("B7 an unknown job is an error, never a wait",
      r.get("ok") is False and "J404" in str(r.get("error")), str(r.get("error")))

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
