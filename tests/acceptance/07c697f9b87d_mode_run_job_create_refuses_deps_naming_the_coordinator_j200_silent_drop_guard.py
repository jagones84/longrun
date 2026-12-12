#!/usr/bin/env python3
"""07c697f9b87d — mode=run job.create refuses deps naming the coordinator (J200 silent-drop guard)

WHY: live J200 put the coordinator as a dep source in mode=run; plan_subjobs
drops the coordinator (it gets no subjob), so the dep vanished silently and the
dependent ran with no upstream. job.create must refuse instead of dropping.
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(tempfile.mkdtemp(), "jobs.json")

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.orchestrate import jobs as J

reg = J.JobRegistry()
# J200 shape: coordinator A1 owns the job, dep points at the coordinator.
r = reg.create(aim="J200 shape", coordinator="A1", agents=["A1", "A2"],
               deps={"A2": ["A1"]}, mode="run")
check("D1 run+coordinator-dep refused",
      r.get("ok") is False and "mode=run" in str(r.get("error", "")),
      str(r)[:200])
# Fan shape (J202): source is a worker, coordinator outside workers' deps.
r2 = reg.create(aim="J202 shape", coordinator="A1", agents=["A1", "A21", "A22"],
                deps={"A22": ["A21"]}, mode="run")
check("D2 worker-source deps accepted", r2.get("ok") is True, str(r2)[:200])
# Coordinator mode keeps the old behaviour (coordinator plans, deps free).
r3 = reg.create(aim="coord mode", coordinator="A1", agents=["A1", "A2"],
                deps={"A2": ["A1"]}, mode="coordinator")
check("D3 coordinator-mode dep on coordinator accepted",
      r3.get("ok") is True, str(r3)[:200])
# update() must refuse the same shape.
if r2.get("ok"):
    jid = r2["job"]["id"]
    u = reg.update(jid, deps={"A22": ["A1"]})
    check("D4 update to coordinator-dep refused",
          u.get("ok") is False and "mode=run" in str(u.get("error", "")),
          str(u)[:200])
else:
    check("D4 update to coordinator-dep refused", False, "setup R2 failed")
# batch__batch retry names the harness action (no second round-trip).
from longrun.agent import agent as A
msg = A._invalid_action_note(
    {"action": "tool", "tool": "batch__batch", "args": {"calls": []}}, "")
check("D5 batch__batch retry names harness action",
      "batch__batch" in msg and '"action":"batch"' in msg, msg[:200])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
