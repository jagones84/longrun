#!/usr/bin/env python3
"""864091b2c603 — autodebug maintenance metrics on a fixture register

WHY: the loop knew opened/closed/repeat counts but NOT how it maintains itself —
no mean-time-to-close, no reopenings, no maintenance share of activity. This pin
locks the observability extension: `maintenance_metrics` (and the report/card that
carry it) compute opened, closed, mean time to close (found_at -> fixed_at, in
seconds over the fixed entries with both stamps), reopenings (entries carrying a
`reopened_at`) and the maintenance share (`maintenance_sessions / active_sessions`
when the caller supplies both — the register read owns no event log).

Deterministic: register text in a temp dir, no model, no server, no network.
Run: python3 tests/acceptance/864091b2c603_*.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.harness.checks import autodebug_register as R  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def entry(name, found, fixed=None, reopened=None, state="fixed"):
    lines = ["---", "id: " + os.path.splitext(name)[0], "found_at: " + found,
             "last_seen: " + found, "status: " + state, "failure_mode: tool_error"]
    if fixed:
        lines.append("fixed_at: " + fixed)
    if reopened:
        lines.append("reopened_at: " + reopened)
        lines.append("reopen_reason: corpus reverify FAILED")
    lines += ["---", "# t", "## Symptom", "x"]
    return R.parse("\n".join(lines) + "\n", name)


# Two fixes closed 1h and 2h after they were found; one of them was later reopened.
e1 = entry("20261228-0800-s-a--FIXED-20261228.md", "2026-12-28 08:00", "2026-12-28 09:00")
e2 = entry("20261229-0800-s-b--FIXED-20261229.md", "2026-12-29 08:00", "2026-12-29 10:00")
# An entry REOPENED in place: it is OPEN again (out of the closed/MTTC sets).
e3 = entry("20261229-0900-s-c--FIXED-20261229.md", "2026-12-29 09:00", "2026-12-29 11:00",
           reopened="2026-12-31 10:00")
e4 = entry("20261230-0800-s-open.md", "2026-12-30 08:00", state="open")

rep = R.report([e1, e2, e3, e4], active_sessions=10, maintenance_sessions=2)
m = rep["maintenance"]
check("A1 opened counts entries with a found_at", m["opened"] == 4, m)
check("A2 closed counts only the fixed+obsolete entries (the reopened one is open)",
      m["closed"] == 2, m)
check("A3 mean-time-to-close is the mean of the fixed spans in seconds",
      m["mttc_secs"] == 5400.0 and m["mttc_n"] == 2, m)
check("A4 reopenings counts the entries carrying a reopened_at",
      m["reopenings"] == 1, m)

rep2 = R.report([e1, e2, e3, e4], active_sessions=10, maintenance_sessions=2)
check("B1 the maintenance share = maintenance/active sessions",
      rep2["maintenance"]["share"] == 0.2, rep2["maintenance"])

rep3 = R.report([e1, e2], active_sessions=None, maintenance_sessions=None)
check("B2 no session counts -> share is None (the read owns no event log)",
      rep3["maintenance"]["share"] is None, rep3["maintenance"])

check("C1 the card names the maintenance metrics",
      "maintenance: opened 4" in R.render(rep) and "mean-time-to-close" in R.render(rep),
      R.render(rep)[-300:])
check("C2 the card names the maintenance share when supplied",
      "maintenance share of activity: 0.2" in R.render(rep), R.render(rep)[-300:])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) and RESULTS else 1)
