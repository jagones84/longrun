#!/usr/bin/env python3
"""The key SUCCESS-METRICS rollup — task rate, cost, latency, escalations, tool errors.

The industry agentic-AI map's metrics quadrant is task success rate, cost & latency
per task, human escalation rate and tool-call accuracy. The RAW data is already
recorded on disk (the per-run ledger, goals, jobs, HITL approvals, the harness step
records, the priced cost ledger), but nothing ROLLS IT UP into one model, so the
operator had to read six stores by hand.

This module is that read. It is PURE (stdlib only, NO `longrun.` imports): every
store DIRECTORY or FILE is passed IN by the CLI/HTTP adapter (`core/forge.py`,
`core/httpapi.py`), and only records whose window timestamp falls in the last
`days` days (by epoch `started`/`ts`) are counted. It never writes, never
classifies a failure (it READS the stored `failure_cause`) and never invents a
datum: an absent store yields `None`, never a fabricated 0.

Public surface:

  * `rollup(runs_dir, goals_dir=None, jobs_file=None, approvals_file=None,
    harness_runs_dir=None, costs_dir=None, days=7, now=None, agent_of=None)` —
    the dict model (see its docstring for the exact field definitions).
  * `render(roll)` — the plain-text card the operator and the CLI print.

Definitions (kept ONE way, consistently across the code paths):

  * tasks.completed — a run whose stored `failure_cause` is None, or a goal whose
    status is `completed`. A run with NO `failure_cause` key is a legacy record:
    it is counted as UNKNOWN, never re-classified here.
  * tasks.failed — a run whose stored `failure_cause` is a classified cause.
  * tasks.abandoned — a run that ended WITHOUT a terminal verdict (its `outcome`
    is `interrupted`/`user_abort`/…) or a goal still `active`/`paused` in the
    window. Excluded from `success_rate` (no verdict to count).
  * success_rate — completed / (completed + failed), or `None` when that
    denominator is 0. A rate with no attempt is not 0.
  * cost_per_task — from the priced cost ledger (per-call `usd`, windowed by call
    `ts`). The run ledger's own `usd` is a per-run sum of the SAME ledger and is
    deliberately NOT added a second time (one money source). `tasks_with_cost` is
    the number of sessions (cost files) that contributed a priced call in the
    window.
  * latency_per_task — the run ledger's `duration_s` over the windowed runs.
  * escalations — HITL approval records in the window. `raised` counts the ones a
    HUMAN faced (every status except `auto_approved`); approved/denied/pending are
    their status counts. `per_completed_task` = raised / completed, `None` when no
    completed task.
  * tool_calls — the harness step records in the window: `calls` every step,
    `errors` the steps whose stored `ok` is False (a step with `ok` None is
    unknown, never an error). `error_rate` = errors / calls, `None` when calls 0.
  * by_agent — the same subset, split per agent/session label. `agent_of` maps a
    record to a label (default: the record's `key`/`session`/`session_id`/`run_id`
    first 8 chars). Empty when no record carries an attributable label.

The harness step records carry `tool`, `ok`, `exit_code` and `ts` but NOT a
per-step `duration_ms` (grep-proven in `harness/record.py`), so no per-tool
latency is reported here. The default harness dir `<data>/harness` may be absent:
its `tool_calls` is then `None`, which is honest, not zero.
"""
from __future__ import annotations

import json
import os
import time

#: The default window (days) — a code fallback only. The live value is
#: `config/tools.yaml` `runtime.metrics_window_days`, read by the adapters.
DEFAULT_WINDOW_DAYS = 7
#: Run outcomes that ended without a terminal verdict — the abandoned set.
ABANDONED_OUTCOMES = ("interrupted", "user_abort", "aborted", "cancelled", "canceled")
_RUNNING = "running"
_GOAL_COMPLETED = "completed"
_GOAL_ABANDONED = ("active", "paused")
_AUTO_APPROVED = "auto_approved"
#: Keys an agent label is read from, in order, when `agent_of` is absent.
_LABEL_KEYS = ("key", "session", "session_id", "run_id", "id")


def _num(value):
    """float(value) or None — a missing/None/garbage timestamp is not 0."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _read_json(path):
    """The parsed JSON at `path`, or None (missing/corrupt — never raises)."""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def _read_dir_json(directory):
    """(records, found) for every `*.json` FILE in `directory` (dirs skipped)."""
    if not directory:
        return [], False
    try:
        names = sorted(os.listdir(directory))
    except OSError:
        return [], False
    out = []
    for name in names:
        if not name.endswith(".json"):
            continue
        path = os.path.join(directory, name)
        if not os.path.isfile(path):
            continue
        obj = _read_json(path)
        if isinstance(obj, dict):
            out.append(obj)
    return out, True


def _read_approvals(path):
    """(records, found) from the approval store file (`{"approvals": [...]}`)."""
    if not path:
        return [], False
    data = _read_json(path)
    if not isinstance(data, dict):
        return [], False
    rows = data.get("approvals")
    return ([r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []), True


def _read_jobs(path):
    """(jobs, found) from the job store (`{"jobs": {id: {…}}}` or a list)."""
    if not path:
        return [], False
    data = _read_json(path)
    if not isinstance(data, dict):
        return [], False
    jobs = data.get("jobs")
    if isinstance(jobs, dict):
        return [j for j in jobs.values() if isinstance(j, dict)], True
    if isinstance(jobs, list):
        return [j for j in jobs if isinstance(j, dict)], True
    return [], True


def _read_cost_files(directory):
    """(files, found) for the per-session cost ledgers: `[(session, rows), …]`."""
    if not directory:
        return [], False
    try:
        names = sorted(os.listdir(directory))
    except OSError:
        return [], False
    out = []
    for name in names:
        if not name.endswith(".json"):
            continue
        path = os.path.join(directory, name)
        if not os.path.isfile(path):
            continue
        rows = _read_json(path)
        if isinstance(rows, list):
            out.append((name[:-5], [r for r in rows if isinstance(r, dict)]))
    return out, True


def _in_window(ts, start, now):
    """True when epoch `ts` is inside [start, now]; a None `ts` is never counted."""
    return ts is not None and start <= ts <= now


def _goal_ts(goal):
    """A goal's window timestamp: its `updated`, else its `created`."""
    ts = _num(goal.get("updated"))
    return ts if ts is not None else _num(goal.get("created"))


def _run_ts(run):
    return _num(run.get("started"))


def _pct(sorted_vals, q):
    """Nearest-rank percentile over an ASCENDING list (None when empty)."""
    n = len(sorted_vals)
    if not n:
        return None
    import math
    idx = max(0, min(n - 1, int(math.ceil(q * n)) - 1))
    return sorted_vals[idx]


def _median(sorted_vals):
    n = len(sorted_vals)
    if not n:
        return None
    mid = n // 2
    if n % 2:
        return sorted_vals[mid]
    return (sorted_vals[mid - 1] + sorted_vals[mid]) / 2.0


def _latency(durations):
    """The latency block from a list of numeric durations (all None when empty)."""
    vals = sorted(durations)
    if not vals:
        return {"mean_s": None, "median_s": None, "p50_s": None, "p90_s": None, "n": 0}
    return {
        "mean_s": round(sum(vals) / len(vals), 3),
        "median_s": round(_median(vals), 3),
        "p50_s": round(_pct(vals, 0.5), 3),
        "p90_s": round(_pct(vals, 0.9), 3),
        "n": len(vals),
    }


def _counts(runs, goals, approvals, harness, cost_files, start, now):
    """The metric subset over already-windowed-record lists (one agent or all).

    `runs`/`goals`/`approvals`/`harness` are record dicts; `cost_files` is a list
    of `(session, rows)`. The window is applied HERE so the same code serves the
    global rollup and each per-agent split.
    """
    completed = failed = abandoned = 0
    durations = []
    for run in runs or ():
        if not _in_window(_run_ts(run), start, now):
            continue
        outcome = str(run.get("outcome") or "").strip().lower()
        if outcome in ABANDONED_OUTCOMES:
            abandoned += 1
        elif outcome != _RUNNING and run.get("ended") is not None:
            if "failure_cause" in run:
                if run.get("failure_cause") is None:
                    completed += 1
                else:
                    failed += 1
        d = _num(run.get("duration_s"))
        if d is not None:
            durations.append(d)
    for goal in goals or ():
        if not _in_window(_goal_ts(goal), start, now):
            continue
        st = str(goal.get("status") or "").strip().lower()
        if st == _GOAL_COMPLETED:
            completed += 1
        elif st in _GOAL_ABANDONED:
            abandoned += 1

    raised = approved = denied = pending = 0
    for rec in approvals or ():
        if not _in_window(_num(rec.get("ts")), start, now):
            continue
        st = str(rec.get("status") or "")
        if st != _AUTO_APPROVED:
            raised += 1
        if st == "approved":
            approved += 1
        elif st == "denied":
            denied += 1
        elif st == "pending":
            pending += 1

    calls = errors = 0
    for rec in harness or ():
        rec_ts = _num(rec.get("ts"))
        for step in (rec.get("steps") or []):
            if not isinstance(step, dict):
                continue
            step_ts = _num(step.get("ts"))
            if not _in_window(step_ts if step_ts is not None else rec_ts, start, now):
                continue
            calls += 1
            if step.get("ok") is False:
                errors += 1

    usd_total = 0.0
    priced = 0
    tasks_with_cost = 0
    for _session, rows in cost_files or ():
        has = False
        for row in rows:
            if not _in_window(_num(row.get("ts")), start, now):
                continue
            usd = _num(row.get("usd"))
            if usd is None:
                continue
            usd_total += usd
            priced += 1
            has = True
        if has:
            tasks_with_cost += 1
    usd_total = round(usd_total, 6) if priced else None

    attempted = completed + failed
    return {
        "tasks": {
            "completed": completed, "failed": failed, "abandoned": abandoned,
            "success_rate": (round(completed / attempted, 4) if attempted else None),
        },
        "cost_per_task": {
            "usd_total": usd_total,
            "usd_per_completed": (round(usd_total / completed, 6)
                                  if usd_total is not None and completed else None),
            "tasks_with_cost": tasks_with_cost,
        },
        "latency_per_task": _latency(durations),
        "escalations": {
            "raised": raised, "approved": approved, "denied": denied, "pending": pending,
            "per_completed_task": (round(raised / completed, 4)
                                   if completed else None),
        },
        "tool_calls": {
            "calls": calls, "errors": errors,
            "error_rate": (round(errors / calls, 4) if calls else None),
        },
    }


def _label(rec, agent_of):
    """The agent/session label of a record: `agent_of` first, else the key set."""
    if agent_of is not None:
        try:
            got = agent_of(rec)
            if got:
                return str(got)
        except Exception:  # noqa: BLE001 — a label probe must never break the rollup
            pass
    for key in _LABEL_KEYS:
        val = rec.get(key)
        if val:
            return str(val)[:8]
    return ""


def rollup(runs_dir, goals_dir=None, jobs_file=None, approvals_file=None,
           harness_runs_dir=None, costs_dir=None, days=DEFAULT_WINDOW_DAYS, now=None,
           agent_of=None):
    """The key-success-metrics model over the stores passed in (see the module note).

    Every store is optional: an absent one is reported `found: false` under
    `sources` and its metrics stay `None`/0 where a None is meaningful — never a
    fabricated 0. `days` is the window; `now` (epoch seconds) makes the window
    deterministic for tests. `agent_of` (callable) names the per-agent split.
    """
    now = float(now if now is not None else time.time())
    days = int(days) if days else DEFAULT_WINDOW_DAYS
    start = now - days * 86400

    runs, runs_found = _read_dir_json(runs_dir)
    goals, goals_found = _read_dir_json(goals_dir)
    jobs, jobs_found = _read_jobs(jobs_file)
    approvals, approvals_found = _read_approvals(approvals_file)
    harness, harness_found = _read_dir_json(harness_runs_dir)
    cost_files, costs_found = _read_cost_files(costs_dir)

    def _windowed(records, ts_of):
        return [r for r in records if _in_window(ts_of(r), start, now)]

    overall = _counts(runs, goals, approvals, harness, cost_files, start, now)

    # Per-agent split: partition every store by its record's label, then reuse
    # `_counts` on each partition. A cost file's label comes from its session name.
    buckets = {}
    for run in runs:
        buckets.setdefault(_label(run, agent_of), {}).setdefault("runs", []).append(run)
    for goal in goals:
        buckets.setdefault(_label(goal, agent_of), {}).setdefault("goals", []).append(goal)
    for rec in approvals:
        buckets.setdefault(_label(rec, agent_of), {}).setdefault("approvals", []).append(rec)
    for rec in harness:
        buckets.setdefault(_label(rec, agent_of), {}).setdefault("harness", []).append(rec)
    for session, rows in cost_files:
        lbl = _label({"session": session}, agent_of)
        buckets.setdefault(lbl, {}).setdefault("cost", []).append((session, rows))
    by_agent = {}
    for lbl, parts in buckets.items():
        if not lbl:
            continue
        by_agent[lbl] = _counts(parts.get("runs") or [], parts.get("goals") or [],
                                parts.get("approvals") or [], parts.get("harness") or [],
                                parts.get("cost") or [], start, now)

    sources = {
        "runs": {"path": runs_dir, "found": runs_found, "records": len(_windowed(runs, _run_ts))},
        "goals": {"path": goals_dir, "found": goals_found, "records": len(_windowed(goals, _goal_ts))},
        "jobs": {"path": jobs_file, "found": jobs_found, "records": len(_windowed(jobs, lambda j: _num(j.get("created"))))},
        "approvals": {"path": approvals_file, "found": approvals_found,
                      "records": len(_windowed(approvals, lambda a: _num(a.get("ts"))))},
        "harness_runs": {"path": harness_runs_dir, "found": harness_found,
                         "records": len(_windowed(harness, lambda h: _num(h.get("ts"))))},
        "costs": {"path": costs_dir, "found": costs_found,
                  "records": sum(len(_windowed(rows, lambda r: _num(r.get("ts"))))
                                 for _s, rows in cost_files)},
    }
    return {
        "window_days": days,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)),
        "tasks": overall["tasks"],
        "cost_per_task": overall["cost_per_task"],
        "latency_per_task": overall["latency_per_task"],
        "escalations": overall["escalations"],
        "tool_calls": overall["tool_calls"],
        "by_agent": by_agent,
        "sources": sources,
    }


def _fmt(value, spec="%.4f"):
    """Format a number, or `n/a` when it is None (never a fake zero)."""
    return "n/a" if value is None else (spec % value if isinstance(value, (int, float)) else str(value))


def render(roll):
    """The plain-text card: window, task rate, cost, latency, escalations, tool errors."""
    roll = roll or {}
    tasks = roll.get("tasks") or {}
    cost = roll.get("cost_per_task") or {}
    lat = roll.get("latency_per_task") or {}
    esc = roll.get("escalations") or {}
    tc = roll.get("tool_calls") or {}
    lines = ["metrics — window %sd | completed %s | failed %s | abandoned %s | success %s"
             % (roll.get("window_days"), tasks.get("completed", 0), tasks.get("failed", 0),
                tasks.get("abandoned", 0), _fmt(tasks.get("success_rate")))]
    lines.append("  cost/task: total %s usd | per completed %s | tasks with cost %d"
                 % (_fmt(cost.get("usd_total"), "%.6f"), _fmt(cost.get("usd_per_completed"), "%.6f"),
                    cost.get("tasks_with_cost", 0)))
    lines.append("  latency/task: mean %ss | median %ss | p50 %ss | p90 %ss (n %d)"
                 % (_fmt(lat.get("mean_s"), "%.3f"), _fmt(lat.get("median_s"), "%.3f"),
                    _fmt(lat.get("p50_s"), "%.3f"), _fmt(lat.get("p90_s"), "%.3f"),
                    lat.get("n", 0)))
    lines.append("  escalations: raised %d | approved %d | denied %d | pending %d | per completed %s"
                 % (esc.get("raised", 0), esc.get("approved", 0), esc.get("denied", 0),
                    esc.get("pending", 0), _fmt(esc.get("per_completed_task"))))
    lines.append("  tool calls: %d | errors %d | error rate %s"
                 % (tc.get("calls", 0), tc.get("errors", 0), _fmt(tc.get("error_rate"))))
    for agent, sub in sorted((roll.get("by_agent") or {}).items()):
        a_tasks = sub.get("tasks") or {}
        a_cost = sub.get("cost_per_task") or {}
        a_calls = sub.get("tool_calls") or {}
        lines.append("  agent %s: completed %s | failed %s | usd %s | calls %s | errors %s"
                     % (agent, a_tasks.get("completed", 0), a_tasks.get("failed", 0),
                        _fmt(a_cost.get("usd_total"), "%.6f"),
                        a_calls.get("calls", 0), a_calls.get("errors", 0)))
    src = roll.get("sources") or {}
    missing = sorted(name for name, info in src.items() if not (info or {}).get("found"))
    if missing:
        lines.append("  missing stores: " + ", ".join(missing))
    elif src:
        lines.append("  sources: all present")
    lines.append("  generated %s" % roll.get("generated_at"))
    return "\n".join(lines)
