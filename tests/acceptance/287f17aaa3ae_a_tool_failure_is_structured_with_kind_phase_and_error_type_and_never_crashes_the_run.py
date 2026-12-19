#!/usr/bin/env python3
"""287f17aaa3ae — a tool failure is structured with kind phase and error type and never crashes the run

WHY: dispatch normalised exit codes (192aa5d8d385) but a handler CRASH, an
unknown tool and a non-dict handler result reached the caller as a bare
`error: "tool error: ..."` string — no typed kind, no phase, no exception
type — and a non-dict result crashed `_dispatch_execute_raw` itself on
`res["tool"] = tool`, escaping as an unstructured harness crash. A caller
cannot isolate/retry/escalate what it cannot classify.

Run: python3 tests/acceptance/287f17aaa3ae_a_tool_failure_is_structured_with_kind_phase_and_error_type_and_never_crashes_the_run.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-toolfail-")
for name, tail in {
    "LONGRUN_DATA_DIR": "data", "LONGRUN_CONFIG_DIR": "cfg",
    "LONGRUN_DB": "events.db", "LONGRUN_SESSIONS_DIR": "sessions",
    "LONGRUN_GRAPH_DIR": "graphs", "LONGRUN_EDITS_DIR": "edits",
    "LONGRUN_RUNS_DIR": "runs", "LONGRUN_MATRIX_SRC": "matrix_src",
    "LONGRUN_MATRIX_DOT": "matrix_dot", "LONGRUN_APPROVALS": "approvals.json",
}.items():
    os.environ[name] = os.path.join(TMP, tail)
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.tools import tools as T  # noqa: E402


def structured(res):
    f = res.get("failure") or {}
    return (res.get("ok") is False and isinstance(f, dict)
            and f.get("tool") and f.get("kind") and f.get("phase")
            and f.get("error_type"))


# handler crash -------------------------------------------------------------
T._DISPATCH["probe.crash"] = lambda args, run_id=None: 1 / 0
res = T.execute("probe.crash", {})
check("a crashing handler returns (never raises)", isinstance(res, dict), res)
check("handler crash is structured: kind=crash phase=handler type=ZeroDivisionError",
      structured(res) and res["failure"]["kind"] == "crash"
      and res["failure"]["phase"] == "handler"
      and res["failure"]["error_type"] == "ZeroDivisionError", res)
check("handler crash keeps the exit-code contract (1)",
      res.get("exit_code") == 1, res.get("exit_code"))
check("observation names the failure kind/phase",
      "crash" in T.observation(res) and "handler" in T.observation(res),
      T.observation(res))

# non-dict handler result -----------------------------------------------------
T._DISPATCH["probe.bad"] = lambda args, run_id=None: None
res = T.execute("probe.bad", {})
check("a non-dict handler result is an invalid_result failure, not a crash",
      structured(res) and res["failure"]["kind"] == "invalid_result", res)

# unknown tool ----------------------------------------------------------------
res = T.execute("probe.nope", {})
check("unknown tool is structured: kind=unknown_tool phase=lookup exit 127",
      structured(res) and res["failure"]["kind"] == "unknown_tool"
      and res["failure"]["phase"] == "lookup" and res.get("exit_code") == 127, res)

# usage failure stays structured ---------------------------------------------
res = T.execute("fs.read", {})
check("missing-args failure carries failure structure too",
      res.get("ok") is False and res.get("exit_code") == 64
      and (res.get("failure") or {}).get("kind") == "usage", res)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
