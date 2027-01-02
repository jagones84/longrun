#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (restart verify signs of life and status fails loud when down) — pins wording/structure/call-shape in core, harness; drift reddens it with the behaviour intact
"""1d1a26ee32a5 — restart verify signs of life and status fails loud when down

WHY: 2026-12-15 (operator): after a restart the agent must PROVE the new code is
serving, and a dead service must SAY so loudly. `forge.py status` printed the
error dict and exited 0 (silent green); no deterministic post-restart checklist
existed.

Run: python3 tests/acceptance/1d1a26ee32a5_restart_verify_signs_of_life_and_status_fails_loud_when_down.py
"""
import os
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


WT = REPO
RV = os.path.join(REPO, "src", "longrun", "harness", "checks",
                  "restart_verify.py")
FORGE = os.path.join(REPO, "forge.py")

src_rv = open(RV, encoding="utf-8").read()
check("V1 check file exists", os.path.exists(RV))
for probe in ("unit_active", "http_root", "code_loaded", "watchdog_armed"):
    check("V2 probe %s present" % probe, '"%s"' % probe in src_rv
          or "'%s'" % probe in src_rv)
check("V3 stdlib only (no harness import)", "from longrun" not in src_rv
      and "import longrun" not in src_rv)
check("V4 env seams for tests", "LONGRUN_RV_SYSTEMCTL" in src_rv
      and "LONGRUN_RV_URL" in src_rv)

# Live: all four signs of life pass on the running service.
p = subprocess.run([sys.executable, RV], capture_output=True, text=True,
                   timeout=60,
                   env={**os.environ, "LONGRUN_RV_REPO": WT})
check("V5 live 4/4 signs of life", p.returncode == 0
      and p.stdout.count("PASS ") >= 4, p.stdout + p.stderr)

# forge.py status: down (closed port) must exit 2 with a FAIL line.
env = dict(os.environ, LONGRUN_URL="http://127.0.0.1:9")
p = subprocess.run([sys.executable, FORGE, "status"], capture_output=True,
                   text=True, timeout=60, cwd=WT, env=env)
check("V6 status down exits 2", p.returncode == 2,
      "exit=%d out=%s err=%s" % (p.returncode, p.stdout[:200],
                                 p.stderr[:200]))
check("V7 status down says FAIL", "FAIL" in p.stderr, p.stderr[:200])

# forge.py status: app answering (even 401 unauthorized) must exit 0.
p = subprocess.run([sys.executable, FORGE, "status"], capture_output=True,
                   text=True, timeout=60, cwd=WT)
check("V8 status up exits 0", p.returncode == 0,
      "exit=%d err=%s" % (p.returncode, p.stderr[:200]))

# cmd_status source: only transport failures fail loud.
src_forge = open(os.path.join(WT, "src", "longrun", "core", "forge.py"),
                 encoding="utf-8").read()
check("V9 transport-only fail-loud",
      'startswith(("cannot reach", "request failed", "HTTP "))' in src_forge)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
