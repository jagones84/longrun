#!/usr/bin/env python3
# REPIN-LOG 2027-01-01 sha256=9211d418488b3344d5713f56e6f52e8ef7957caaa0fd3dc917a0e308759c2358 checks=9 justification: A2 froze the XDG_RUNTIME_DIR lock-home derivation verbatim; that derivation was the 2027-01-01 two-batteries defect (operator order: one lock home + checkable --status flag). A2 now pins the fixed home; all behavioural checks unchanged.
"""aca5e3401371 — at most ONE battery may run per host, and a second must say so.

THE CASE (2026-12-27). Seven worktrees each ran a full 12-worker battery with no
cross-worktree mutual exclusion, so N agents meant N parallel sweeps and the X11
desktop lost the box (98% on all 20 cores, swap full, NVRM OOM). `evo_lock` covers
git verbs only, never the battery.

The fix is a host-scoped flock taken before the first test starts and held for the
whole run: the kernel releases it when the holder dies, so a crash leaves NO stale
lock. A second caller fails fast (exit 3) with a message NAMING the holder.

This pins the behaviour: while one process holds the lock a battery run does NOT
start; once released it does. It holds the lock itself with the SAME primitive the
battery uses (flock(2), via python `fcntl.flock`), so the test proves the real lock,
not a mock of it.

2027-01-01 (operator order, repin justified in the REPIN-LOG): the original A2
froze the XDG_RUNTIME_DIR derivation verbatim — and that derivation WAS a
defect: shells with XDG set locked /run/user/<uid>, shells without it locked
~/.longrun, so two batteries ran "independently" on one host. The home is now
fixed ($HOME/.longrun, explicit LONGRUN_BATTERY_LOCK_DIR override only) and
`battery.sh --status` is the checkable flag. A2 pins the new invariant; every
behavioural check (A1/A3/B/C) is unchanged.

Run: python3 tests/acceptance/aca5e3401371_two_concurrent_batteries_serialize_on_one_host_lock.py
"""
import fcntl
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


def run_battery(lockdir):
    """A dryrun battery (prints the plan, runs no test) against a private lock dir."""
    env = dict(os.environ)
    for k in ("LONGRUN_BATTERY_TESTS", "LONGRUN_BATTERY_FULL", "LONGRUN_BATTERY_JOBS",
              "LONGRUN_BATTERY_WORKERS", "LONGRUN_BATTERY_WAIT"):
        env.pop(k, None)
    env["LONGRUN_BATTERY_LOCK_DIR"] = lockdir
    env["LONGRUN_BATTERY_DRYRUN"] = "1"
    env["LONGRUN_BATTERY_NICED"] = "1"  # skip the nice re-exec: not what this test checks
    r = subprocess.run(["bash", BATTERY], cwd=REPO, env=env, capture_output=True,
                       text=True, timeout=120)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


src = open(BATTERY, encoding="utf-8").read() if os.path.isfile(BATTERY) else ""

# ---- A. the lock is taken, host-scoped, and DERIVED (never a hard-coded path) -----
check("A1 the battery takes an flock", "flock -n 9" in src or "flock -w " in src)
check("A2 the lock path is ONE fixed home for every caller, never environment-split",
      'LOCK_BASE="${LONGRUN_BATTERY_LOCK_DIR:-$HOME/.longrun}"' in src)
_lock_block = src[src.find("host lock"):src.find("Per-run RESULTS dir")]
check("A3 no machine-specific absolute home path in the lock block",
      re.search(r"/home/[a-z]+/", _lock_block) is None)

tmp = tempfile.mkdtemp(prefix="sf-lock-")
lockdir = os.path.join(tmp, "locks")
os.makedirs(lockdir, exist_ok=True)

# ---- B. while the lock is HELD, a battery run does not start ---------------------
lf = open(os.path.join(lockdir, "longrun-battery.lock"), "a")
try:
    fcntl.flock(lf, fcntl.LOCK_EX | fcntl.LOCK_NB)
    rc_held, out_held = run_battery(lockdir)
    check("B1 a run while the lock is held exits 3", rc_held == 3, rc_held)
    check("B2 and the message NAMES the host lock (fail fast, no silent wait)",
          "already holds the host lock" in out_held, out_held[-300:])
    check("B3 and it did NOT start (no plan printed)", "DRYRUN" not in out_held)
finally:
    fcntl.flock(lf, fcntl.LOCK_UN)
    lf.close()

# ---- C. once the lock is FREE, a battery run starts ------------------------------
rc_free, out_free = run_battery(lockdir)
check("C1 a run with the lock free exits 0", rc_free == 0, rc_free)
check("C2 and it starts (plan printed)", "DRYRUN" in out_free)

print()
passed = sum(1 for r in RESULTS if r)
print("aca5e3401371: %d/%d PASS" % (passed, len(RESULTS)))
sys.exit(0 if passed == len(RESULTS) else 1)
