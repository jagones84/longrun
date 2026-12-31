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
from longrun.harness import metrics_rollup as M  # noqa: E402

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


import atexit  # noqa: E402
_tmpdir = tempfile.TemporaryDirectory(prefix="metrics-rollup-")
atexit.register(_tmpdir.cleanup)          # never leaks the fixture dir
tmp = _tmpdir.name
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
check("A1 completed = 1 run (failure_cause None) — runs ONLY, goals are their own block",
      t["completed"] == 1, t)
check("A2 failed = 1 run with a classified failure_cause", t["failed"] == 1, t)
check("A3 abandoned = the 1 ended-without-verdict run; the in-flight one is `running`, "
      "never abandoned (a live turn is not given up on)",
      t["abandoned"] == 1 and t["running"] == 1, t)
check("A4 success_rate = completed/(completed+failed) over RUNS", t["success_rate"] == 0.5, t)
g = roll["goals"]
check("A5 the GOALS store is its own block (1 completed, 1 active) — never added to tasks",
      g["completed"] == 1 and g["abandoned"] == 1 and g["success_rate"] == 0.5, g)
j = roll["jobs"]
check("A6 the JOBS store is folded in (read, counted, never merged into a rate)",
      j["in_window"] == 1 and j["by_status"].get("done") == 1, j)

c = roll["cost_per_task"]
check("B1 usd_total sums priced calls in the window", c["usd_total"] == 1.75, c)
check("B2 usd_per_completed = total / completed (runs only)", c["usd_per_completed"] == 1.75, c)
check("B3 tasks_with_cost = files contributing a priced call in the window",
      c["tasks_with_cost"] == 2, c)

lat = roll["latency_per_task"]
check("C1 latency = TERMINAL runs only (done 10s + failed 20s; the abort and the\n      running run are excluded)", lat["mean_s"] == 15.0 and lat["n"] == 2, lat)
check("C2 latency median 15.0 (mean of 10,20) and nearest-rank p50 10.0",
      lat["median_s"] == 15.0 and lat["p50_s"] == 10.0, lat)
check("C3 latency p90 (nearest rank over 2 terminal runs)", lat["p90_s"] == 20.0, lat)

e = roll["escalations"]
check("D1 escalations raised = human-facing (auto_approved excluded)",
      e["raised"] == 3 and e["approved"] == 1 and e["denied"] == 1 and e["pending"] == 1, e)
check("D2 escalations per completed task = raised/completed (runs)",
      e["per_completed_task"] == 3.0, e)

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
check("H2 the card names the task rate (runs only)",
      "completed 1" in card and "success 0.5000" in card, card)
check("H2b the card shows goals and jobs as their own lines",
      "goals (separate unit): completed 1" in card and "jobs: in window 1" in card, card)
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

# ── J · round-2 review items, pinned on the same fixtures ───────────────────
# (a) a non-numeric / missing `days` falls back to the default, never raises
for bad in ("abc", None, object()):
    try:
        r = M.rollup(runs_dir=runs_dir, days=bad, now=NOW)
        check("J1 days=%r falls back to the default instead of raising" % (bad,),
              r["window_days"] == M.DEFAULT_WINDOW_DAYS, r["window_days"])
    except Exception as exc:  # noqa: BLE001
        check("J1 days=%r falls back to the default instead of raising" % (bad,), False, exc)
check("J2 a non-numeric `now` falls back to the wall clock (no raise)",
      isinstance(M.rollup(runs_dir=runs_dir, days=7, now="nope")["generated_at"], str))

# (b) the window is BOUNDED: 1..90, negatives refused
try:
    M.clamp_days(-3)
    check("J3 a negative window is refused", False, "no ValueError")
except ValueError:
    check("J3 a negative window is refused", True)
check("J4 a huge window is CLAMPED to MAX_WINDOW_DAYS",
      M.clamp_days(10 ** 6) == M.MAX_WINDOW_DAYS, M.clamp_days(10 ** 6))
check("J5 the rollup clamps a huge days to the same cap",
      M.rollup(runs_dir=runs_dir, days=10 ** 6, now=NOW)["window_days"] == M.MAX_WINDOW_DAYS)

# (c) an approval status is normalised (strip + lower) like every other store
edge = os.path.join(tmp, "approvals-edge.json")
with open(edge, "w", encoding="utf-8") as fh:
    json.dump({"approvals": [
        {"id": "e1", "ts": NOW - 10, "status": "  APPROVED "},
        {"id": "e2", "ts": NOW - 20, "status": "Auto_Approved"},
        {"id": "e3", "ts": NOW - 30, "status": " Denied"}]}, fh)
edge_roll = M.rollup(runs_dir=None, approvals_file=edge, days=7, now=NOW)
check("J6 an approval status is normalised before counting (approved/denied/auto)",
      edge_roll["escalations"]["approved"] == 1
      and edge_roll["escalations"]["denied"] == 1
      and edge_roll["escalations"]["raised"] == 2, edge_roll["escalations"])

# (d) labels do not collide: two sessions sharing the first 8 chars stay apart
collide = os.path.join(tmp, "runs-collide")
os.makedirs(collide, exist_ok=True)
for key, outcome in (("abc12345-ONE", "done"), ("abc12345-TWO", "error")):
    with open(os.path.join(collide, "%s.json" % key), "w", encoding="utf-8") as fh:
        json.dump({"key": key, "started": NOW - 100, "ended": NOW - 50,
                   "outcome": outcome, "failure_cause": None if outcome == "done" else "x",
                   "duration_s": 1.0}, fh)
col_roll = M.rollup(runs_dir=collide, days=7, now=NOW)
check("J7 two sessions sharing the first 8 chars keep distinct agent labels",
      len(col_roll["by_agent"]) == 2 and "abc12345-ONE" in col_roll["by_agent"]
      and "abc12345-TWO" in col_roll["by_agent"], sorted(col_roll["by_agent"]))

# (e) the window filter runs BEFORE bucketing: an out-of-window record creates no bucket
buck = os.path.join(tmp, "runs-bucket")
os.makedirs(buck, exist_ok=True)
with open(os.path.join(buck, "old.json"), "w", encoding="utf-8") as fh:
    json.dump({"key": "only-outside", "started": NOW - 40 * DAY, "ended": NOW - 39 * DAY,
               "outcome": "done", "failure_cause": None, "duration_s": 5.0}, fh)
with open(os.path.join(buck, "new.json"), "w", encoding="utf-8") as fh:
    json.dump({"key": "inside", "started": NOW - 100, "ended": NOW - 50,
               "outcome": "done", "failure_cause": None, "duration_s": 5.0}, fh)
buck_roll = M.rollup(runs_dir=buck, days=7, now=NOW)
check("J8 an OUT-OF-WINDOW record creates no by_agent bucket",
      set(buck_roll["by_agent"]) == {"inside"}, sorted(buck_roll["by_agent"]))

# (f) `sources` carries no filesystem path (it is served over HTTP)
leaks = []

def _walk_sources(obj, trail=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == "path":
                leaks.append(trail + "/" + k)
            _walk_sources(v, trail + "/" + str(k))
_walk_sources(roll["sources"])
check("J9 sources carries NO filesystem path", not leaks, leaks)
check("J10 sources still reports found + records per store",
      roll["sources"]["runs"]["found"] is True and roll["sources"]["runs"]["records"] == 4
      and "truncated" in roll["sources"]["runs"], roll["sources"]["runs"])

# (g) the READ is BOUNDED: a directory with more files than the cap says so
_old_cap = M.MAX_STORE_FILES
M.MAX_STORE_FILES = 1
try:
    cap_roll = M.rollup(runs_dir=collide, days=7, now=NOW)
except Exception as exc:  # noqa: BLE001
    cap_roll = None
    check("J11 a directory larger than MAX_STORE_FILES is capped, never scanned whole",
          False, exc)
else:
    check("J11 a directory larger than MAX_STORE_FILES is capped and says truncated",
          cap_roll["sources"]["runs"]["records"] <= 1
          and cap_roll["sources"]["runs"]["truncated"] is True, cap_roll["sources"]["runs"])
finally:
    M.MAX_STORE_FILES = _old_cap

# ── K · the tool-call SOURCE: the events journal outranks the step records ──
# Measured 2026-12-31: the live host has NO `data/harness/runs` dir, so the step
# records alone reported `tool-call rate n/a` while the events journal held every
# `tool.result`. The journal is now the source when it has rows in the window,
# and the two stores are NEVER summed (one number, one source).
import sqlite3  # noqa: E402

events_db = os.path.join(tmp, "events.db")
conn = sqlite3.connect(events_db)
conn.execute("create table events (id integer primary key, ts real, kind text, data text)")
conn.executemany("insert into events (ts, kind, data) values (?,?,?)", [
    (NOW - 100, "tool.result", json.dumps({"session": "aaaa1111", "tool": "shell",
                                           "ok": True})),
    (NOW - 200, "tool.result", json.dumps({"session": "aaaa1111", "tool": "fs.read",
                                           "ok": False})),
    (NOW - 300, "tool.result", json.dumps({"session": "bbbb2222", "tool": "x",
                                           "ok": False})),
    (NOW - 400, "chat.delta", json.dumps({"text": "not a tool call"})),
    (NOW - 20 * DAY, "tool.result", json.dumps({"session": "old", "ok": False})),
])
conn.commit()
conn.close()

ev_roll = M.rollup(runs_dir=runs_dir, harness_runs_dir=harness_dir, events_db=events_db,
                   days=7, now=NOW)
tc = ev_roll["tool_calls"]
check("K1 the events journal is the tool-call source: 3 calls / 2 errors in window "
      "(and it is NOT summed with the 3 harness steps)",
      tc["calls"] == 3 and tc["errors"] == 2, tc)
check("K2 the event window filter excludes the older call and the non-tool event",
      ev_roll["sources"]["tool_events"]["found"] is True
      and ev_roll["sources"]["tool_events"]["records"] == 3,
      ev_roll["sources"]["tool_events"])
check("K3 per-agent tool calls follow the journal's session",
      ev_roll["by_agent"].get("aaaa1111", {}).get("tool_calls", {}).get("calls") == 2
      and ev_roll["by_agent"].get("bbbb2222", {}).get("tool_calls", {}).get("calls") == 1,
      ev_roll["by_agent"].get("aaaa1111"))

# no journal -> the step records are the source (the fallback that already existed)
no_ev = M.rollup(runs_dir=runs_dir, harness_runs_dir=harness_dir, days=7, now=NOW)
check("K4 with no journal the step records are still used (3 calls / 1 error)",
      no_ev["tool_calls"]["calls"] == 3 and no_ev["tool_calls"]["errors"] == 1,
      no_ev["tool_calls"])
# a journal with rows OUTSIDE the window is not a source -> honest n/a, never 0
old_db = os.path.join(tmp, "events-old.db")
conn = sqlite3.connect(old_db)
conn.execute("create table events (id integer primary key, ts real, kind text, data text)")
conn.execute("insert into events (ts, kind, data) values (?,?,?)",
             (NOW - 40 * DAY, "tool.result", json.dumps({"ok": False})))
conn.commit()
conn.close()
old_roll = M.rollup(runs_dir=None, events_db=old_db, days=7, now=NOW)
check("K5 a journal with no row in the window leaves the rate None, not 0",
      old_roll["tool_calls"]["calls"] == 0 and old_roll["tool_calls"]["error_rate"] is None,
      old_roll["tool_calls"])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) and RESULTS else 1)
