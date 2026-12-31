#!/usr/bin/env python3
"""d456ec040534 — diagnostics bounded within one second via a global last-good, and an external stale-restart closes the self-heal bootstrap gap

WHY (measured live, 2026-12-26):
  * `/api/diagnostics` answered in 3.0 s — above the module's own declared "~1 s"
    bound — because its cache is keyed on `(session, model, host)` and the WebUI
    asks with its session + selected model, so EVERY UI call was cold and paid
    the whole deadline.
  * A merge landed at 15:12 while the process had started at 15:01, so the
    service served the PRE-merge build for ~20 min. The in-process self-heal
    (`core/diagnostics_remediation.py`) is imported at process start, so a build that
    PREDATES it has no trigger: it cannot bootstrap itself, and the watchdog's
    port probe reads a healthy-but-OLD build as fine.

Contract pinned here:
  A  deploy/longrun-stale-restart.sh: restarts the unit when `restart_verify.py`
     fails `code_loaded` AND the unit is active; a passing check, an inactive
     unit, or LONGRUN_STALE_NO_RESTART=1 restart nothing.
  B  deploy/install-watchdog.sh wires that script as the watchdog service's
     `ExecStartPost` (one tick, both duties).
  C  diagnostics.collect_bounded: the FIRST-ever report is bounded (≤ ~1 s, not
     3), and a call whose exact key is cold answers AT ONCE from the GLOBAL
     last-good (marked stale), never the deadline.
  D  config/tools.yaml carries `diagnostics_deadline_secs: 1`.

Deterministic: a fake `systemctl`, no server, no network beyond localhost.
Run: python3 tests/acceptance/d456ec040534_diagnostics_bounded_within_one_second_via_a_global_last_good_and_an_external_stale_restart_closes_the_self_heal_bootstrap_gap.py
"""
import os
import subprocess
import sys
import tempfile
import threading
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# ----------------------------------------------------- A: stale-restart script
_SCRIPT = os.path.join(REPO, "deploy", "longrun-stale-restart.sh")

with tempfile.TemporaryDirectory() as tmp:
    fake = os.path.join(tmp, "systemctl")
    state_file = os.path.join(tmp, "state")
    log = os.path.join(tmp, "calls")
    with open(fake, "w", encoding="utf-8") as fh:
        fh.write("#!/usr/bin/env bash\n"
                 "echo \"$*\" >> \"$SYSCALL_LOG\"\n"
                 "case \"$*\" in\n"
                 "  *show*ActiveState*) cat \"$STATE_FILE\" ;;\n"
                 "  *) exit 0 ;;\n"
                 "esac\n")
    os.chmod(fake, 0o755)

    def run(state, report, extra=None):
        with open(state_file, "w", encoding="utf-8") as fh:
            fh.write(state)
        open(log, "w").close()
        env = dict(os.environ,
                   LONGRUN_WD_SYSTEMCTL=fake,
                   LONGRUN_WD_UNIT="longrun",
                   LONGRUN_WD_REPO=REPO,
                   LONGRUN_STALE_REPORT_CMD="printf '%s' \"$FAKE_REPORT\"",
                   FAKE_REPORT=report,
                   SYSCALL_LOG=log, STATE_FILE=state_file)
        if extra:
            env.update(extra)
        p = subprocess.run(["bash", _SCRIPT], capture_output=True, text=True,
                           timeout=30, env=env)
        calls = open(log).read()
        return p.returncode, calls

    _FAIL = "PASS unit_active\nFAIL code_loaded :: process started 1 vs HEAD x\n2/4"
    _PASS = "PASS unit_active\nPASS code_loaded\nPASS http_root\nPASS watchdog_armed\n4/4"

    rc1, c1 = run("active", _FAIL)
    check("A1 a stale ACTIVE unit is restarted",
          rc1 == 0 and "restart longrun" in c1, (rc1, c1))
    rc2, c2 = run("active", _PASS)
    check("A2 a current unit is left alone",
          rc2 == 0 and "restart" not in c2, (rc2, c2))
    rc3, c3 = run("inactive", _FAIL)
    check("A3 a STOPPED unit is the operator's business, never restarted",
          rc3 == 0 and "restart" not in c3, (rc3, c3))
    rc4, c4 = run("active", _FAIL, {"LONGRUN_STALE_NO_RESTART": "1"})
    check("A4 the dry-run switch suppresses the restart",
          rc4 == 0 and "restart" not in c4, (rc4, c4))

# ------------------------------------------------------- B: install wiring
_INSTALL = open(os.path.join(REPO, "deploy", "install-watchdog.sh"),
                encoding="utf-8").read()
check("B1 the watchdog installer wires the post-step on the same tick",
      "ExecStartPost=/bin/bash $REPO/deploy/longrun-stale-restart.sh" in _INSTALL
      and "ExecStart=$PY $WATCHDOG" in _INSTALL)
check("B2 the post-step script is executable in the repo (mode 100755)",
      os.access(_SCRIPT, os.X_OK)
      and subprocess.run(["git", "-C", REPO, "ls-files", "-s",
                          "deploy/longrun-stale-restart.sh"],
                         capture_output=True, text=True).stdout.startswith("100755"))

# ------------------------------------------------------- C: diagnostics bound
from longrun.core import diagnostics as DIAG  # noqa: E402

_oc = dict(DIAG._COLLECT_CACHE)
_og = dict(DIAG._COLLECT_GLOBAL)
_orun = DIAG._COLLECT_RUNNING["on"]
_gate = threading.Event()


def _slow(**kw):
    _gate.wait(timeout=30)
    return {"ok": True, "issues": [], "generated_at": time.time(),
            "summary": {"errors": 0, "warnings": 0, "info": 0, "actionable": 0}}
try:
    DIAG._COLLECT_CACHE.update({"key": None, "ts": 0.0, "report": None})
    DIAG._COLLECT_GLOBAL.update({"ts": 0.0, "report": None})
    DIAG._COLLECT_RUNNING["on"] = False
    t0 = time.perf_counter()
    r1 = DIAG.collect_bounded(collect_fn=_slow)
    e1 = time.perf_counter() - t0
    check("C1 the first-ever report is bounded to ~1 s, not 3",
          e1 < 2.0 and r1.get("computing") is True, (e1, r1))

    DIAG._COLLECT_CACHE.update({"key": None, "ts": 0.0, "report": None})
    DIAG._COLLECT_GLOBAL.update({"ts": time.monotonic(),
                                 "report": {"ok": True, "issues": [],
                                            "summary": {"actionable": 0}}})
    DIAG._COLLECT_RUNNING["on"] = False
    t0 = time.perf_counter()
    r2 = DIAG.collect_bounded(session_id="sess-9", model="m",
                              collect_fn=_slow)
    e2 = time.perf_counter() - t0
    check("C2 a cold exact key answers AT ONCE from the global last-good",
          e2 < 0.5 and r2.get("ok") is True and r2.get("stale") is True
          and r2.get("computing") is not True, (e2, r2))
finally:
    _gate.set()
    time.sleep(0.05)
    DIAG._COLLECT_CACHE.update(_oc)
    DIAG._COLLECT_GLOBAL.update(_og)
    DIAG._COLLECT_RUNNING["on"] = _orun

_DIAG = open(os.path.join(REPO, "src/longrun/core/diagnostics.py"),
             encoding="utf-8").read()
check("C3 the code carries the 1 s default and the global last-good slot",
      "isinstance(_dl_v, (int, float)) else 1.0" in _DIAG
      and "_COLLECT_GLOBAL" in _DIAG)

# ------------------------------------------------------------- D: config key
_CFG = open(os.path.join(REPO, "config/tools.yaml"), encoding="utf-8").read()
check("D1 the config carries diagnostics_deadline_secs: 1",
      "diagnostics_deadline_secs: 1" in _CFG)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
