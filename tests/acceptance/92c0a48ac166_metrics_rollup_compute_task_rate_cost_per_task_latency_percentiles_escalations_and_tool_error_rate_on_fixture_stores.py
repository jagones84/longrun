#!/usr/bin/env python3
"""92c0a48ac166 — metrics rollup: task rate, cost/latency per task, escalations, tool errors

WHY: the agentic-AI map's metrics quadrant (task success rate, cost & latency per
task, human escalation rate, tool-call accuracy) was fully recorded on disk but
never ROLLED UP — nothing under `src/` turned the run ledger, goals, approvals,
harness step records and the priced cost ledger into one model. This pin locks the
pure rollup on hand-computed FIXTURES (temp dirs, never the live data home):
counts + rates, the window filter, the honesty rule (absent store -> None, never 0),
the rendered card, and the per-agent split.

Deterministic: temp-dir fixtures, no model, no server, no network.
Run: python3 tests/acceptance/92c0a48ac166_*.py
"""
import json
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.harness.checks import metrics_rollup as M  # noqa: E402

RESULTS = []
NOW = 1_800_000_000.0          # a fixed clock so the window is deterministic
DAY = 86400


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def write_json(path, obj):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh)


tmp = tempfile.mkdtemp(prefix="metrics-rollup-")
runs_dir = os.path.join(tmp, "runs")
goals_dir = os.path.join(tmp, "goals")
harness_dir = os.path.join(tmp, "harness", "runs")
costs_dir = os.path.join(tmp, "costs")
for d in (runs_dir, goals_dir, harness_dir, costs_dir):
    os.makedirs(d, exist_ok=True)
approvals_file = os.path.join(tmp, "approvals-v02.json")
jobs_file = os.path.join(tmp, "jobs.json")

# --- runs: 1 completed, 1 failed, 1 abandoned, 1 still running, 1 OUTSIDE window.
write_json(os.path.join(runs_dir, "aaaa1111.json"),
           {"key": "aaaa1111", "started": NOW - 3600, "ended": NOW - 3000,
            "outcome": "done", "failure_cause": None, "duration_s": 10.0})
write_json(os.path.join(runs_dir, "bbbb2222.json"),
           {"key": "bbbb2222", "started": NOW - 7200, "ended": NOW - 6000,
            "outcome": "error", "failure_cause": "harness", "duration_s": 20.0})
write_json(os.path.join(runs_dir, "dddd4444.json"),
           {"key": "dddd4444", "started": NOW - 1800, "ended": NOW - 1000,
            "outcome": "user_abort", "failure_cause": None, "duration_s": 30.0})
write_json(os.path.join(runs_dir, "eeee5555.json"),
           {"key": "eeee5555", "started": NOW - 2000, "ended": None, "outcome": "running"})
write_json(os.path.join(runs_dir, "cccc3333.json"),
           {"key": "cccc3333", "started": NOW - 20 * DAY, "ended": NOW - 19 * DAY,
            "outcome": "done", "failure_cause": None, "duration_s": 999.0})

# --- goals: 1 completed (counts), 1 still active (abandoned).
write_json(os.path.join(goals_dir, "g1g1g1g1.json"),
           {"session": "g1g1g1g1", "status": "completed", "updated": NOW - 1000})
write_json(os.path.join(goals_dir, "g2g2g2g2.json"),
           {"session": "g2g2g2g2", "status": "active", "updated": NOW - 2000})

# --- approvals: 3 human-facing (1 pending, 1 approved, 1 denied), 1 auto, 1 outside.
write_json(approvals_file, {"approvals": [
    {"id": "a1", "ts": NOW - 100, "status": "pending"},
    {"id": "a2", "ts": NOW - 200, "status": "approved"},
    {"id": "a3", "ts": NOW - 300, "status": "denied"},
    {"id": "a4", "ts": NOW - 400, "status": "auto_approved"},
    {"id": "a5", "ts": NOW - 20 * DAY, "status": "approved"},
]})

# --- jobs: present but not folded into the task counts (auditability only).
write_json(jobs_file, {"jobs": {"J1": {"status": "done", "created": NOW - 500}}, "seq": 1})

# --- harness step records: 3 calls / 1 error in window, 1 call outside.
write_json(os.path.join(harness_dir, "aaaa1111.json"), {
    "session_id": "aaaa1111", "ts": NOW - 1000, "steps": [
        {"tool": "shell", "ok": True, "ts": NOW - 1000},
        {"tool": "fs.read", "ok": False, "ts": NOW - 900},
        {"tool": "x", "ok": None, "ts": NOW - 800}]})
write_json(os.path.join(harness_dir, "bbbb2222.json"), {
    "session_id": "bbbb2222", "ts": NOW - 20 * DAY, "steps": [
        {"tool": "y", "ok": False, "ts": NOW - 20 * DAY}]})

# --- cost ledgers: priced calls, windowed by call ts.
write_json(os.path.join(costs_dir, "aaaa1111.json"),
           [{"ts": NOW - 100, "usd": 0.5}, {"ts": NOW - 200, "usd": 1.0},
            {"ts": NOW - 20 * DAY, "usd": 9.0}])
write_json(os.path.join(costs_dir, "bbbb2222.json"), [{"ts": NOW - 300, "usd": 0.25}])
write_json(os.path.join(costs_dir, "cccc3333.json"), [{"ts": NOW - 20 * DAY, "usd": 9.0}])

roll = M.rollup(runs_dir=runs_dir, goals_dir=goals_dir, jobs_file=jobs_file,
                approvals_file=approvals_file, harness_runs_dir=harness_dir,
                costs_dir=costs_dir, days=7, now=NOW)

t = roll["tasks"]
check("A1 completed = 1 run (failure_cause None) + 1 goal + the windowed ones",
      t["completed"] == 2, t)
check("A2 failed = 1 run with a classified failure_cause", t["failed"] == 1, t)
check("A3 abandoned = 1 user_abort run + 1 active goal", t["abandoned"] == 2, t)
check("A4 success_rate = completed/(completed+failed)", t["success_rate"] == 0.6667, t)

c = roll["cost_per_task"]
check("B1 usd_total sums priced calls in the window", c["usd_total"] == 1.75, c)
check("B2 usd_per_completed = total / completed", c["usd_per_completed"] == 0.875, c)
check("B3 tasks_with_cost = files contributing a priced call in the window",
      c["tasks_with_cost"] == 2, c)

lat = roll["latency_per_task"]
check("C1 latency mean over the windowed run durations",
      lat["mean_s"] == 20.0 and lat["n"] == 3, lat)
check("C2 latency median = p50", lat["median_s"] == 20.0 and lat["p50_s"] == 20.0, lat)
check("C3 latency p90 (nearest rank)", lat["p90_s"] == 30.0, lat)

e = roll["escalations"]
check("D1 escalations raised = human-facing (auto_approved excluded)",
      e["raised"] == 3 and e["approved"] == 1 and e["denied"] == 1 and e["pending"] == 1, e)
check("D2 escalations per completed task = raised/completed",
      e["per_completed_task"] == 1.5, e)

tc = roll["tool_calls"]
check("E1 tool calls / errors in the window (ok None is not an error)",
      tc["calls"] == 3 and tc["errors"] == 1, tc)
check("E2 tool error rate = errors/calls", tc["error_rate"] == 0.3333, tc)

# (b) window filter: the outside-window run is EXCLUDED (4 runs are inside).
check("F1 the window filter excludes the older run", roll["sources"]["runs"]["records"] == 4,
      roll["sources"]["runs"])
check("F2 the outside-window approval is excluded", roll["sources"]["approvals"]["records"] == 4,
      roll["sources"]["approvals"])

# (c) honesty: an absent store yields None (derived), never a fabricated 0.
empty = M.rollup(runs_dir=None, goals_dir=None, jobs_file=None, approvals_file=None,
                 harness_runs_dir=None, costs_dir=None, days=7, now=NOW)
check("G1 absent stores -> success_rate None, not 0", empty["tasks"]["success_rate"] is None,
      empty["tasks"])
check("G2 absent stores -> usd_total None, not 0.0", empty["cost_per_task"]["usd_total"] is None,
      empty["cost_per_task"])
check("G3 absent stores -> latency None, not 0", empty["latency_per_task"]["mean_s"] is None
      and empty["latency_per_task"]["n"] == 0, empty["latency_per_task"])
check("G4 absent stores -> tool error_rate None, not 0", empty["tool_calls"]["error_rate"] is None,
      empty["tool_calls"])
check("G5 sources name every missing store",
      all(not s["found"] for s in empty["sources"].values()), empty["sources"])

# (d) the rendered card carries the window and the key numbers.
card = M.render(roll)
check("H1 the card names the window", "window 7d" in card, card)
check("H2 the card names the task rate", "completed 2" in card and "success 0.6667" in card, card)
check("H3 the card marks the missing stores on the empty roll",
      "missing stores:" in M.render(empty), M.render(empty))

# (e) the per-agent split attributes two sessions correctly (default key = first 8).
by = roll["by_agent"]
check("I1 the default split buckets the two sessions",
      by.get("aaaa1111", {}).get("tasks", {}).get("completed") == 1
      and by.get("bbbb2222", {}).get("tasks", {}).get("failed") == 1, sorted(by))
check("I2 the per-agent tool calls follow the session",
      by.get("aaaa1111", {}).get("tool_calls", {}).get("calls") == 3
      and by.get("bbbb2222", {}).get("tool_calls", {}).get("calls") == 0, by.get("aaaa1111"))
check("I3 the per-agent cost follows the session",
      by.get("aaaa1111", {}).get("cost_per_task", {}).get("usd_total") == 1.5,
      by.get("aaaa1111"))
collapsed = M.rollup(runs_dir=runs_dir, goals_dir=goals_dir, costs_dir=costs_dir,
                     days=7, now=NOW, agent_of=lambda r: "ALL")
check("I4 a custom agent_of collapses the split to one label", set(collapsed["by_agent"]) == {"ALL"},
      sorted(collapsed["by_agent"]))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) and RESULTS else 1)
