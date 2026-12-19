#!/usr/bin/env python3
"""bf589de78367 — spec D point 14: a verifier/check failure reports
expected vs observed + file:line + one concrete next step.

Measured at HEAD 400391c8: `plan/verify.py` DID name file:line+advice for the
syntax gate, but a red verification command (verify() / closeout_gate) handed
the model only the raw tail of the output — no structured expected/observed,
no extracted location, no next step. `failure_report()` is the one builder;
both red paths carry it.

Run: python3 tests/acceptance/bf589de78367_spec_d_verifier_failure_report_carries_expected_observed_location_and_next_step.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.plan import verify as v  # noqa: E402

OUT = ("collected 3 items\ntests/test_math.py:42: AssertionError: 1 + 1 != 3\n"
       "FAILED tests/test_math.py::test_add\n1 failed in 0.12s\n")

check("A1 failure_report exists", hasattr(v, "failure_report"))
if hasattr(v, "failure_report"):
    rep = v.failure_report(OUT, command="python3 -m pytest -q", path="src/x.py")
    check("A2 expected names the command and its green condition",
          "python3 -m pytest -q" in rep.get("expected", "") and "exit 0" in rep.get("expected", ""),
          rep)
    check("A3 observed carries the decisive failure line, not the whole dump",
          "AssertionError" in rep.get("observed", "") and len(rep.get("observed", "")) <= 300,
          rep)
    check("A4 location is the file:line extracted from the output",
          rep.get("location") == "tests/test_math.py:42", rep)
    check("A5 next_step is concrete (re-run the same command)",
          "python3 -m pytest -q" in rep.get("next_step", ""), rep)
    rep2 = v.failure_report("", command="make test", path="src/y.py")
    check("A6 empty output still yields a report (location falls back to the path)",
          rep2.get("location") == "src/y.py" and bool(rep2.get("observed")), rep2)

# Integration: closeout_gate (strict) red path carries the structured report.
v.reset_closeout_memo()
node = {"id": "n1", "mutated": "stamp1", "evidence": [], "paths": ["src/x.py"]}
ok, report, observed = v.closeout_gate(
    node, workspace=REPO, c={"closeout": True, "command": "python3 -m pytest -q"},
    check=lambda **kw: (False, OUT), diag=lambda: {"issues": []})
check("B1 a red closeout refuses the close", ok is False and observed is False, report)
fail = report.get("failure") or {}
check("B2 the closeout report carries failure.expected/observed/location/next_step",
      all(fail.get(k) for k in ("expected", "observed", "location", "next_step")), report)
check("B3 the closeout failure location is the extracted file:line",
      fail.get("location") == "tests/test_math.py:42", fail)

src = open(os.path.join(REPO, "src", "longrun", "plan", "verify.py"), encoding="utf-8").read()
check("B4 verify() (per-edit path) also builds the report",
      src.count("failure_report(") >= 3, src.count("failure_report("))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
