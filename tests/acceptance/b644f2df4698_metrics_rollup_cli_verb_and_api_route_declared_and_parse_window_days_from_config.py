#!/usr/bin/env python3
"""b644f2df4698 — metrics rollup: CLI verb, API route, and the config window

WHY: the rollup is only reachable if its THREE wired surfaces agree — a CLI verb
(`forge metrics`), a declared route (`api_metrics` -> `GET /api/metrics`) and the
shipped config window (`runtime.metrics_window_days` in BOTH `config/tools.yaml`
and its example). A half-wire (verb with no route, or a knob the code reads but
the configs do not carry) is a defect. This pin locks them together.

Deterministic: reads the live parser + ROUTES + the two config files, no server.
Run: python3 tests/acceptance/b644f2df4698_*.py
"""
import argparse
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmpdir = tempfile.TemporaryDirectory(prefix="metrics-cli-")
_tmp = _tmpdir.name
_prev_env = {k: os.environ.get(k)
             for k in ("LONGRUN_CONFIG_DIR", "LONGRUN_SESSIONS_DIR")}
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_tmp, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")
os.makedirs(os.environ["LONGRUN_CONFIG_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import forge  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as fh:
        return fh.read()


# A: the route is declared once, as GET.
check("A1 ROUTES declares api_metrics as GET /api/metrics",
      forge.ROUTES.get("api_metrics") == ("GET", "/api/metrics"),
      forge.ROUTES.get("api_metrics"))

# B: the CLI verb exists in the live parser.
ap = forge._build_parser()
parsers = {}
for act in ap._actions:
    if isinstance(act, argparse._SubParsersAction):
        parsers = dict(act.choices)
check("B1 the 'metrics' verb is a live parser", "metrics" in parsers, sorted(parsers)[:5])
if "metrics" in parsers:
    ns = parsers["metrics"].parse_args([])
    check("B2 the verb dispatches to cmd_metrics", getattr(ns, "fn", None) is forge.cmd_metrics,
          getattr(ns, "fn", None))
    check("B3 the verb accepts --days and --json",
          ns.days == 0 and getattr(ns, "json", None) is False, vars(ns))

# C: the server serves the path under GET.
check("C1 httpapi serves path == /api/metrics",
      'path == "/api/metrics"' in read("src", "longrun", "core", "httpapi.py"))

# D: the window knob is shipped in BOTH configs (same structure, no user data).
check("D1 config/tools.yaml carries runtime metrics_window_days: 7",
      "metrics_window_days: 7" in read("config", "tools.yaml"))
check("D2 the example config carries the same knob",
      "metrics_window_days: 7" in read("config", "examples", "tools.example.yaml"))

# E: the code fallback agrees with the shipped default.
check("E1 the forge code default is metrics_window_days: 7",
      forge._METRICS_RUNTIME_DEFAULTS.get("metrics_window_days") == 7,
      forge._METRICS_RUNTIME_DEFAULTS)

# F: the store anchors are resolved from their owner modules (7 keys, no literal
# path) by ONE public resolver, shared by the CLI verb AND the HTTP endpoint.
dirs = forge.metrics_sources()
check("F1 metrics_sources resolves every store anchor, the events journal included",
      set(dirs) == {"runs_dir", "goals_dir", "jobs_file", "approvals_file",
                    "harness_runs_dir", "costs_dir", "events_db"}, sorted(dirs))
check("F2 the harness anchor points at the harness runs subdir",
      os.path.basename(dirs["harness_runs_dir"]) == "runs", dirs["harness_runs_dir"])
check("F3 the HTTP endpoint reads the SAME resolver (no second anchor dict)",
      "forge.metrics_sources()" in read("src", "longrun", "core", "httpapi.py")
      and "runs_dir=_runmetrics.RUNS_DIR" not in read("src", "longrun", "core", "httpapi.py"))

# G: the window is a BOUNDED knob in the adapter too (1..90, negatives refused)
from longrun.harness import metrics_rollup as _M  # noqa: E402
check("G1 the CLI refuses a negative --days with exit 2",
      forge.cmd_metrics(argparse.Namespace(days=-3, json=True)) == 2)
check("G2 the CLI clamps a huge --days to MAX_WINDOW_DAYS (no full-store scan)",
      _M.clamp_days(10 ** 6) == _M.MAX_WINDOW_DAYS)
check("G3 httpapi validates+clamps the day window (clamp_days / 400 on negative)",
      "clamp_days" in read("src", "longrun", "core", "httpapi.py")
      and "return self._send(400" in read("src", "longrun", "core", "httpapi.py"))

for k, _v in _prev_env.items():
    if _v is None:
        os.environ.pop(k, None)
    else:
        os.environ[k] = _v
_tmpdir.cleanup()

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) and RESULTS else 1)
