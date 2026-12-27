#!/usr/bin/env python3
"""33f53e633218 — scripted-turn fixtures isolate LONGRUN_DATA_HOME.

WHY (autodebug janitor round 2026-12-27): the real register held fake-path
entries `20261226-1230-263d-C-read-loop-9695ecae.md` (`/x/big.py`,
reads_this_turn: 0) and `20261226-1230-nostop-A-read-loop-36eb7b0c.md`
(`/x/ARCHITECTURE.md`). Their sources are scripted-turn acceptance tests
263d18e43c30 and 741a6dd00165: both stubbed the gate and ran real
`chat_once` turns but set only the leaf dirs (CONFIG_DIR, SESSIONS_DIR, ...)
and never `LONGRUN_DATA_HOME`, so `paths.HOME_DIR` stayed the operator's
real home and every repeat/read-loop crossing those turns triggered was
mechanically registered into the REAL ~/.longrun/autodebug/ register.

Contract pinned here:
  A  both fixtures set LONGRUN_DATA_HOME to a dir under their own TMP
     scratch (before importing longrun), so HOME_DIR resolves there;
  B  running 263d18e43c30 with a marker real home leaves NO new entry in
     the marker register (its crossings land in its own TMP home);
  C  the fixtures still pass their own contracts (exit 0).

Deterministic: subprocess runs of the two pins, marker home in TMP.
Run: python3 tests/acceptance/33f53e633218_*.py
"""
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail and not ok else ""))


FIXTURES = [
    "263d18e43c30_repeat_guard_progress_gate_legit_rhythm_and_repeated_reads_do_not_stop_a_progressing_turn.py",
    "741a6dd00165_a_successful_repeat_can_never_kill_a_turn_cache_receipt_warning_event_budgets_only.py",
    "d093011acec5_a_varying_max_bytes_fs_read_loop_on_one_path_is_blocked_pre_dispatch_and_unrelated_progress_does_not_reset_the_blocked_chain_but_an_edit_to_the_path_re_allows_reads.py",
    "ee2f020cb216_a_turn_that_only_re_reads_identical_bytes_amid_rotating_harness_injections_stops_no_progress_by_the_fact_free_cap_never_by_a_repeat_stop.py",
]

# A) static: both fixtures isolate the data home before importing longrun.
for fn in FIXTURES:
    src = open(os.path.join(REPO, "tests", "acceptance", fn), encoding="utf-8").read()
    check("A %s sets LONGRUN_DATA_HOME under TMP" % fn[:8],
          'os.environ["LONGRUN_DATA_HOME"] = os.path.join(TMP, "home")' in src)
    _dh, _imp = src.find("LONGRUN_DATA_HOME"), src.find("from longrun")
    check("A %s sets it before importing longrun" % fn[:8],
          _dh != -1 and _imp != -1 and _dh < _imp)

# B+C) behavioural: run the smaller fixture with a marker real home; the
# marker register must stay empty and the pin must pass.
marker = tempfile.mkdtemp(prefix="lr-marker-home-")
env = dict(os.environ)
env["LONGRUN_DATA_HOME"] = marker
env.pop("LONGRUN_DATA_DIR", None)
proc = subprocess.run(
    [sys.executable, os.path.join(REPO, "tests", "acceptance", FIXTURES[0])],
    capture_output=True, text=True, env=env, timeout=600)
check("C 263d18e43c30 still passes (exit 0)", proc.returncode == 0,
      proc.stdout[-500:] + proc.stderr[-500:])
reg = os.path.join(marker, "autodebug")
leftovers = sorted(os.listdir(reg)) if os.path.isdir(reg) else []
check("B no crossing polluted the marker (real) register", leftovers == [], leftovers)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
