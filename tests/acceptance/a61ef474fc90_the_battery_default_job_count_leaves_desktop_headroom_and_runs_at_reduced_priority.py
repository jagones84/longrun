#!/usr/bin/env python3
"""a61ef474fc90 — the battery must not claim the whole box by default.

THE CASE (2026-12-27). `JOBS = min(nproc,12)` assumed the battery owned the machine.
On nproc=20 that is 12 workers, and the X11/GNOME desktop shares the same cores and
unified memory, so the sweep pinned all 20 cores and OOM'd the GPU context.

The fix, pinned here against the battery's own plan (`LONGRUN_BATTERY_DRYRUN=1`):
  * the default job count leaves headroom — nproc/3, floor 2, cap 12 (so nproc=20 -> 6);
  * an EXPLICIT LONGRUN_BATTERY_JOBS still wins (the operator asked for it);
  * the whole tree runs at a positive niceness, so the desktop wins every race.

Run: python3 tests/acceptance/a61ef474fc90_the_battery_default_job_count_leaves_desktop_headroom_and_runs_at_reduced_priority.py
"""
import os
import re
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BATTERY = os.path.join(REPO, "tests", "battery.sh")

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def dryrun(extra):
    env = dict(os.environ)
    for k in ("LONGRUN_BATTERY_TESTS", "LONGRUN_BATTERY_FULL", "LONGRUN_BATTERY_JOBS",
              "LONGRUN_BATTERY_WORKERS", "LONGRUN_BATTERY_WAIT", "LONGRUN_BATTERY_NICED"):
        env.pop(k, None)
    env["LONGRUN_BATTERY_LOCK_DIR"] = extra.pop("_lockdir")
    env["LONGRUN_BATTERY_DRYRUN"] = "1"
    env.update(extra)
    r = subprocess.run(["bash", BATTERY], cwd=REPO, env=env, capture_output=True,
                       text=True, timeout=120)
    return (r.stdout or "") + (r.stderr or "")


tmp = tempfile.mkdtemp(prefix="sf-jobs-")

# ---- A. the default leaves desktop headroom ---------------------------------------
ncpu = os.cpu_count() or 4
expected = max(2, min(12, ncpu // 3))
out = dryrun({"_lockdir": tmp})
m = re.search(r"^PARALLEL_JOBS=(\d+)", out, re.M)
jobs = int(m.group(1)) if m else -1
check("A1 the plan reports a job count", m is not None, out[-200:])
check("A2 the default equals nproc/3 (floor 2, cap 12)", jobs == expected,
      "jobs=%s expected=%s nproc=%s" % (jobs, expected, ncpu))
check("A3 the default leaves the desktop cores free (jobs < nproc)", jobs < ncpu,
      "jobs=%s nproc=%s" % (jobs, ncpu))
check("A4 it is never the whole box at 12 on a 20-core host (the incident)",
      not (ncpu == 20 and jobs == 12), "jobs=%s" % jobs)

# ---- B. an explicit job count still wins ------------------------------------------
out2 = dryrun({"_lockdir": tmp, "LONGRUN_BATTERY_JOBS": "4"})
m2 = re.search(r"^PARALLEL_JOBS=(\d+)", out2, re.M)
check("B1 LONGRUN_BATTERY_JOBS overrides the default",
      m2 is not None and int(m2.group(1)) == 4, m2.group(0) if m2 else out2[-200:])

# ---- C. the tree runs at reduced priority -----------------------------------------
pm = re.search(r"^PRIORITY nice_cfg=(\d+) nice_eff=(-?\d+)", out, re.M)
check("C1 the plan reports the priority", pm is not None, out[-200:])
if pm:
    check("C2 the effective niceness is positive (desktop wins)", int(pm.group(2)) >= 1,
          pm.group(0))
    check("C3 the configured niceness is positive", int(pm.group(1)) >= 1, pm.group(0))

print()
passed = sum(1 for r in RESULTS if r)
print("a61ef474fc90: %d/%d PASS" % (passed, len(RESULTS)))
sys.exit(0 if passed == len(RESULTS) else 1)
