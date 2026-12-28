#!/usr/bin/env python3
"""d984270486eb — the diagnostics report measures each check's time and names one that took minutes

WHY: on 2026-12-28 every service start left the Diagnostics panel on the cold
"still computing" placeholder for ~215 s, while the same collect() ran in ~5 s in
a fresh process and the events log held NO line naming a slow step — the slow
check was invisible. `collect()` now records the wall-clock time of every check
in `metrics.check_ms` and `run_checks` logs a WARNING for any check over 2 s, so
the ONE check that holds a boot names itself.

Pins:
  A  `run_checks(..., timings)` fills the dict with each check's ms;
  B  a check over 2 s is logged as a WARNING naming it; a fast one is silent;
  C  the old one-argument call still works (backward compatible);
  D  a RAISING check still gets a timing (the measurement is in `finally`);
  E  `collect()` reports `metrics.check_ms` naming every registered check.

Deterministic and offline: no model, no network, no server — checks are stubs.
Run: python3 tests/acceptance/d984270486eb_the_diagnostics_report_measures_each_check_s_time_and_names_one_that_took_minutes.py
"""
import logging
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_TMP = tempfile.mkdtemp(prefix="sf-diag-timings-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(_TMP, "data")
os.environ["LONGRUN_DATA_HOME"] = os.path.join(_TMP, "home")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_TMP, "cfg")
os.environ["LONGRUN_OFFLINE"] = "1"
for _d in ("data", "home", "cfg"):
    os.makedirs(os.path.join(_TMP, _d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import diagnostics as diag  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


class _Capture(logging.Handler):
    def __init__(self):
        super().__init__()
        self.records = []

    def emit(self, record):
        self.records.append(record)


def _capture_warnings(fn):
    """Run fn with a handler attached to the diagnostics logger; return records."""
    cap = _Capture()
    cap.setLevel(logging.WARNING)
    diag.log.addHandler(cap)
    try:
        fn()
    finally:
        diag.log.removeHandler(cap)
    return [r for r in cap.records if r.levelno >= logging.WARNING]


# ---- A + B) a SLOW check is timed and NAMED; a fast one is silent -------------
_timings = {}
_recs = _capture_warnings(lambda: diag.run_checks(
    [("slow-source", lambda: (time.sleep(2.05), [])[1]),
     ("fast-source", lambda: [])],
    _timings))
check("A1 the timings dict holds both checks",
      set(_timings) == {"slow-source", "fast-source"}, _timings)
check("A2 the slow check is measured at >= 2000 ms",
      _timings.get("slow-source", 0) >= 2000.0, _timings)
check("A3 the fast check is measured below 2000 ms",
      _timings.get("fast-source", 9e9) < 2000.0, _timings)
check("B1 exactly ONE warning is logged for the slow check",
      len(_recs) == 1, [r.getMessage() for r in _recs])
check("B2 the warning NAMES the slow check",
      bool(_recs) and "slow-source" in _recs[0].getMessage(),
      [r.getMessage() for r in _recs])

# ---- C) backward compatible: the old one-argument call still works ------------
_issues_old = diag.run_checks([("x", lambda: [{"code": "a"}])])
check("C1 a one-argument run_checks returns the issues unchanged",
      _issues_old == [{"code": "a"}], _issues_old)

# ---- D) a RAISING check still gets a timing (measured in `finally`) ----------
_t2 = {}


def _boom():
    raise RuntimeError("boom")


_issues_boom = diag.run_checks([("boom-source", _boom)], _t2)
check("D1 a raising check is timed anyway",
      "boom-source" in _t2 and _t2["boom-source"] >= 0.0, _t2)
check("D2 a raising check still lands a safe finding",
      any(i.get("code") == "diagnostics.check_failed" for i in _issues_boom),
      _issues_boom)

# ---- E) collect() reports check_ms naming every registered check --------------
_report = diag.collect()
_ms = (_report.get("metrics") or {}).get("check_ms") or {}
_expected = {"authentication", "configuration", "model providers", "channels",
             "backup", "overlays", "governance", "guardrails", "mcp", "knowledge",
             "sandbox", "service freshness", "worktrees"}
check("E1 collect() reports metrics.check_ms", bool(_ms), list(_ms))
check("E2 every registered check is named", _expected <= set(_ms), sorted(set(_ms)))
check("E3 every measurement is a non-negative number",
      all(isinstance(v, (int, float)) and v >= 0 for v in _ms.values()), _ms)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
