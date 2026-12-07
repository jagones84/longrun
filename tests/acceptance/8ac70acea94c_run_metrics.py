#!/usr/bin/env python3
"""8ac70acea94c: the per-run operational metrics are DERIVED from the record + ledger,
never stored twice. Pins `harness/run_metrics.derive` (the design-layer numbers:
tool success rate, retry rate, distinct tools, cost per step) and `for_id` (which
reads the two owners only). Source: S-2026-12-04-005 observability layer;
arXiv:2605.23950 harness-aware trajectory metrics.
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
TMP = tempfile.mkdtemp(prefix="sf-v1526-")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "RUNS_DIR", "GRAPH_DIR", "EDITS_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.harness import run_metrics as rm  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# A record shaped like harness.record.build(): three tool steps, the middle one
# failed and the third repeats the same tool (a retry).
REC = {
    "run_id": "r1", "session_id": "s1",
    "budget": {"steps": 3, "seconds": 4.5, "tokens": 1200, "usd": 0.6, "calls": 2},
    "steps": [
        {"n": 1, "tool": "fs.read", "ok": True},
        {"n": 2, "tool": "shell", "ok": False, "error": "exit 1"},
        {"n": 3, "tool": "shell", "ok": True},
    ],
}
LEDGER = {"outcome": "done", "stop_reason": None, "failure_cause": None,
          "tokens": 1200, "usd": 0.6}

m = rm.derive(REC, LEDGER)
check("1a tool_calls counts every step", m["tool_calls"] == 3, m["tool_calls"])
check("1b tool_success_rate is ok/total", m["tool_success_rate"] == round(2 / 3, 3), m["tool_success_rate"])
check("1c a failed step is counted", m["tool_failures"] == 1, m["tool_failures"])
check("1d distinct tools are deduplicated", m["distinct_tools"] == ["fs.read", "shell"], m["distinct_tools"])
check("1e a same-tool step after a failure is one retry", m["retries"] == 1, m["retries"])
check("1f retry_rate is retries/total", m["retry_rate"] == round(1 / 3, 3), m["retry_rate"])
check("1g cost_per_step divides usd by steps", m["cost_per_step"] == round(0.6 / 3, 6), m["cost_per_step"])
check("1h the ledger's failure_cause passes through", m["failure_cause"] is None, m["failure_cause"])
check("1i the schema is named", m["schema"] == rm.FORMAT, m["schema"])

# An empty record must not invent numbers.
e = rm.derive({}, None)
check("2a an empty record has no rates", e["tool_success_rate"] is None and e["retry_rate"] is None, e)
check("2b an empty record has no cost per step", e["cost_per_step"] is None, e["cost_per_step"])

# for_id reads the ledger owner; a bogus id is None, a real one is a full dict.
from longrun.model import runmetrics  # noqa: E402
runmetrics.finish("s1", outcome="done", steps=3, tokens=10)
got = rm.for_id("s1")
check("3a for_id finds a known ledger key", isinstance(got, dict) and got["outcome"] == "done", got)
check("3b for_id returns None for an unknown id", rm.for_id("does-not-exist") is None)
check("3c for_id returns None for an empty id", rm.for_id("") is None)

# A RUN id (the ledger is session-keyed, the runs table has no session column)
# falls back to its own trace so the endpoint still reports tokens/cost/status.
from longrun.util import tracing  # noqa: E402
_real_trace = tracing.get_run_trace
tracing.get_run_trace = lambda rid: (
    {"run_id": rid, "kind": "chat", "tokens_in": 5, "tokens_out": 7,
     "cost_usd": 0.01, "status": "done"} if rid == "run-xyz" else None)
try:
    rt = rm.for_id("run-xyz")
    check("4a a run id falls back to its trace", isinstance(rt, dict) and rt["tokens"] == 12, rt)
    check("4b the run's cost, outcome and kind are carried",
          rt["usd"] == 0.01 and rt["outcome"] == "done" and rt.get("kind") == "chat", rt)
finally:
    tracing.get_run_trace = _real_trace

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
