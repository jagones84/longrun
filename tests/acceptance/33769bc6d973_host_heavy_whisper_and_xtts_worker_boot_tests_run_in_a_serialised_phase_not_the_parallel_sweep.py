#!/usr/bin/env python3
"""33769bc6d973 — the real whisper/XTTS worker-boot tests must not run in the sweep.

THE CASE (2026-12-27). Several acceptance tests boot the REAL speech stack
(`longrun.util.stt_worker` = whisper, `longrun.util.tts_worker` = coqui XTTS) and load
multi-hundred-MB / GB models. Dropped into a 12-way sweep their loads ran on CPU (the
GPU was 6% during the incident, so `--device auto` fell back) and pinned all 20 cores,
filled swap and OOM'd the GPU graphics context.

The fix: those tests are a NAMED class (WORKER_TESTS in tests/battery.sh), removed from
the parallel sweep and run in a dedicated SINGLE-WORKER phase — same files, same
assertions, never skipped. This pins the ROUTING, read from the battery's own plan
(`LONGRUN_BATTERY_DRYRUN=1`), so a future edit cannot quietly fold them back in.

Run: python3 tests/acceptance/33769bc6d973_host_heavy_whisper_and_xtts_worker_boot_tests_run_in_a_serialised_phase_not_the_parallel_sweep.py
"""
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BATTERY = os.path.join(REPO, "tests", "battery.sh")

# The stems the worker class MUST contain: each boots the real whisper/XTTS stack.
HEAVY = [
    "c29df57eb4d4_stt_worker_env",
    "5fed7baae438_stt_idle_exit",
    "330a143e0ca8_voice_finds_what_is_installed",
    "3bd1def3e794_voice_upload_auth",
    "b73e24d88657_stt_language",
    "4bace32f5c24_voice_stt_tts_status_has_one_source_of_truth",
]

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


def phase(out, tag):
    return {ln.split(" ", 1)[1] for ln in out.splitlines() if ln.startswith(tag + " ")}


src = open(BATTERY, encoding="utf-8").read() if os.path.isfile(BATTERY) else ""

# ---- A. the class is declared, with its rationale, in the battery -----------------
check("A1 WORKER_TESTS is a declared list", "WORKER_TESTS=" in src)
check("A2 every heavy stem is in the declaration",
      all(s in src for s in HEAVY),
      [s for s in HEAVY if s not in src])
check("A3 a dedicated single-worker phase exists", "PHASE serial-workers" in src)
check("A4 the phase is serial, not parallel (jobs=1)", "xargs -P 1" in src)

tmp = tempfile.mkdtemp(prefix="sf-worker-")

# ---- B. default: the heavy tests are SERIAL, never in the parallel sweep -----------
out = dryrun({"_lockdir": tmp})
parallel = phase(out, "PARALLEL")
serial = phase(out, "SERIAL")
check("B0 the plan printed both phases", bool(parallel) and bool(serial))
for stem in HEAVY:
    check("B %s runs in the serial phase" % stem, stem in serial)
    check("B %s is NOT in the parallel sweep" % stem, stem not in parallel)

# ---- C. LONGRUN_BATTERY_WORKERS=0 opts the phase out entirely ---------------------
out0 = dryrun({"_lockdir": tmp, "LONGRUN_BATTERY_WORKERS": "0"})
parallel0 = phase(out0, "PARALLEL")
serial0 = phase(out0, "SERIAL")
check("C1 the serial phase is empty when workers are disabled", serial0 == set(), serial0)
check("C2 and none of the heavy tests leaked into the parallel sweep",
      all(s not in parallel0 for s in HEAVY))

print()
passed = sum(1 for r in RESULTS if r)
print("33769bc6d973: %d/%d PASS" % (passed, len(RESULTS)))
sys.exit(0 if passed == len(RESULTS) else 1)
