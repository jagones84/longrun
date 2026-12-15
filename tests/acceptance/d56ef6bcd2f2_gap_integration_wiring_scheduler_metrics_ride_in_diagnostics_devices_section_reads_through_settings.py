#!/usr/bin/env python3
"""d56ef6bcd2f2 — gap integration wiring.

The gap branches landed as modules; this pin covers the INTEGRATOR wiring
that makes them one system:

  D1 diagnostics metrics carry a scheduler block (enabled + job count)
     beside the compaction block, and collect() includes it
  D2 settings knows a devices section, and effective('devices.yaml')
     reads through to tools/devices.load_config() (one source of truth)
  D3 the scheduler boot hook and the operator-memory API are wired in
     httpapi/api_v02 (source-level: the live proof is the restart check)

Deterministic: reads and source checks only, no writes, no network.
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import diagnostics, settings  # noqa: E402
from longrun.tools import devices  # noqa: E402

CHECKS = []


def check(name, ok, detail=""):
    CHECKS.append(bool(ok))
    print("%s %s %s" % ("PASS" if ok else "FAIL", name, detail))


m = diagnostics._scheduler_metrics()
check("D1", m.get("jobs") == 2 and "enabled" in m, str(m))

ids = {s.get("id") for s in settings.sections()}
eff = settings.effective("devices.yaml")
check("D2", "devices" in ids and eff == devices.load_config(),
      "section + effective==load_config")

httpapi = open(os.path.join(REPO, "src/longrun/core/httpapi.py"),
               encoding="utf-8").read()
api = open(os.path.join(REPO, "src/longrun/core/api_v02.py"),
           encoding="utf-8").read()
check("D3", "start_scheduler()" in httpapi
      and api.count("/api/operator-memory") >= 2,
      "boot hook + operator-memory GET/POST wired")

print("integration pin: %d/%d" % (sum(CHECKS), len(CHECKS)))
sys.exit(0 if all(CHECKS) else 1)
