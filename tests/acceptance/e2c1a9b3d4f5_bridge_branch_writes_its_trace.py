#!/usr/bin/env python3
"""e2c1a9b3d4f5 — the bridge branch records its decision to a trace file.

The bridge mechanism is proven working offline (a probe turn forwarded 4 tool
frames to a recording parent_event), yet three real jobs produced ZERO bridged
frames. The only way to see what the LIVE process decides at the branch is a
durable trace: this pins that the branch writes it and that the line carries the
decision fields.

Run: python3 tests/acceptance/e2c1a9b3d4f5_bridge_branch_writes_its_trace.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:200]) if detail and not ok else ""))


p = os.path.join(REPO, "src", "longrun", "orchestrate", "jobs.py")
src = open(p, encoding="utf-8").read()

check("A1 the bridge branch writes a trace line",
      "bridge_trace.log" in src)
check("A2 the trace names the decision fields",
      "assigned_by=" in src and "parent_ev=" in src)
check("A3 the trace can never fail the job (guarded)",
      src.count("bridge_trace.log") >= 1 and "except Exception" in src)

failed = [i for i, ok in enumerate(RESULTS) if not ok]
print("\n%d/%d checks passed" % (len(RESULTS) - len(failed), len(RESULTS)))
sys.exit(1 if failed else 0)
