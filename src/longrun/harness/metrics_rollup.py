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
    harness_runs_dir=None, costs_dir=None, events_db=None, days=7, now=None,
    agent_of=None)` — the dict model (see its docstring for the field
    definitions).
  * `render(roll)` — the plain-text card the operator and the CLI print.

Definitions (kept ONE way, consistently across the code paths):

  * tasks.* — RUNS ONLY (one canonical task source, so units never mix).
    `tasks.completed` is a run whose stored `failure_cause` is None; a run with
    NO `failure_cause` key is a legacy record, counted as UNKNOWN and never
    re-classified here. `tasks.failed` is a run with a classified cause, and
    `tasks.abandoned` a run that ENDED without a terminal verdict (its `outcome`
    is `interrupted`/`user_abort`/…). A run STILL in flight is `tasks.running`,
    never `abandoned`: a turn started minutes ago has not been given up on, and
    calling it abandoned would print a false number to the operator.
  * goals — the GOALS store, reported as its own block (`completed`,
    `abandoned` = still `active`/`paused`) so a goal and a run are never added
    together: they are different units (evolve.review 2026-12-31).
  * success_rate — run-based: completed / (completed + failed), or `None` when
    that denominator is 0. A rate with no attempt is not 0.
  * jobs — the job store folded in as `jobs.in_window` + `jobs.by_status` (a job
    is neither a run nor a goal; it is counted, never merged into a rate).
  * cost_per_task — from the priced cost ledger (per-call `usd`, windowed by call
    `ts`). The run ledger's own `usd` is a per-run sum of the SAME ledger and is
    deliberately NOT added a second time (one money source). `tasks_with_cost` is
    the number of sessions (cost files) that contributed a priced call in the
    window.
  * latency_per_task — the run ledger's `duration_s` over the TERMINAL runs
    only (completed or failed): a running/abandoned duration is not a task time.
  * escalations — HITL approval records in the window. `raised` counts the ones a
    HUMAN faced (every status except `auto_approved`); approved/denied/pending are
    their status counts. `per_completed_task` = raised / completed, `None` when no
    completed task.
  * tool_calls — ONE source, chosen by presence: the events journal
    (`tool.result`, read-only) when it has rows in the window, else the per-run
    step records. `calls` counts every call, `errors` the ones whose stored `ok`
    is False (an `ok` of None is unknown, never an error). `error_rate` =
    errors / calls, `None` when calls 0. The two sources are NEVER summed.
  * by_agent — the same subset, split per agent/session label. `agent_of` maps a
    record to a label (default: the record's own `key`/`session`/`session_id`/
    `run_id`, WHOLE — a truncated 8-char label collided distinct sessions).
    Empty when no record carries an attributable label.

Neither tool-call source carries a per-step duration (the step records have no
`duration_ms`, grep-proven in `harness/record.py`), so no per-tool latency is
reported here. A deployment may have NEITHER store — measured 2026-12-31: the
harness record dir is absent on the live host while the events journal is not,
which is exactly why the journal is the primary source. With both absent,
`tool_calls` stays 0 and `error_rate` is `None`, which is honest, not a zero.
"""
from __future__ import annotations

import json
import os
import time

#: The result format the CLI emits with (the checker contract, aicb): a plain
#: TEXT card — `render()` — and the JSON model is available with `--json`.
FORMAT = "text"

#: The default window (days) — a code fallback only. The live value is
#: `config/tools.yaml` `runtime.metrics_window_days`, read by the adapters.
DEFAULT_WINDOW_DAYS = 7
#: The window is a KNOB, not a free variable: 1..MAX_WINDOW_DAYS. A negative or
#: zero window would measure the wrong (future/zero-width) slice; an unbounded one
#: loads every store. (evolve.review 2026-12-31)
MAX_WINDOW_DAYS = 90
#: Bounds for the READ: a metrics endpoint must never walk an unbounded store.
MAX_STORE_FILES = 2000
MAX_STORE_BYTES = 8 * 1024 * 1024
MAX_STORE_RECORDS = 5000
#: The events DB is a single growing file: the tool-call read takes the newest N
#: rows only, so a metrics call can never scan the whole journal.
MAX_EVENT_ROWS = 20000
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


def clamp_days(value, default=DEFAULT_WINDOW_DAYS, maximum=MAX_WINDOW_DAYS):
    """The ONE window validator: an int in 1..`maximum`.

    Empty/None/non-numeric -> `default` (a knob never crashes a read). A NEGATIVE
    or zero window is REFUSED with ValueError: `-3` days would silently measure the
    future and `0` would look like "everything". A too-large window is CLAMPED to
    `maximum` — a metrics endpoint may not be turned into a whole-store scan.
    """
    if value in (None, ""):
        return int(default)
    try:
        n = float(value)
    except (TypeError, ValueError):
        return int(default)
    if n != n:                      # NaN
        return int(default)
    if n <= 0:
        raise ValueError("days must be >= 1 (got %r)" % (value,))
    return int(min(float(maximum), n))


def window_days(value, default=DEFAULT_WINDOW_DAYS):
    """`clamp_days` that NEVER raises — the rollup's own fallback (review item 4)."""
    try:
        return clamp_days(value, default)
    except ValueError:
        return int(default)


def _read_json(path):
    """The parsed JSON at `path`, or None (missing/corrupt/oversize — never raises)."""
    try:
        if os.path.getsize(path) > MAX_STORE_BYTES:
            return None             # a store file larger than the cap is not a metric
        with open(path, encoding="utf-8", errors="replace") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def _read_dir_json(directory):
    """(records, found, truncated) for the `*.json` FILES in `directory`.

    BOUNDED (evolve.review 2026-12-31): at most MAX_STORE_FILES files are read;
    a directory that had more says `truncated: true` instead of quietly reporting
    a partial count as the whole.
    """
    if not directory:
        return [], False, False
    try:
        names = [n for n in sorted(os.listdir(directory)) if n.endswith(".json")]
    except OSError:
        return [], False, False
    truncated = len(names) > MAX_STORE_FILES
    out = []
    for name in names[:MAX_STORE_FILES]:
        path = os.path.join(directory, name)
        if not os.path.isfile(path):
            continue
        obj = _read_json(path)
        if isinstance(obj, dict):
            out.append(obj)
    return out, True, truncated


def _read_approvals(path):
    """(records, found) from the approval store file (`{"approvals": [...]}`)."""
    if not path:
        return [], False
    data = _read_json(path)
    if not isinstance(data, dict):
        return [], False
    rows = data.get("approvals")
    rows = [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []
    return rows[-MAX_STORE_RECORDS:], True      # bounded read (newest kept)


def _read_jobs(path):
    """(jobs, found) from the job store (`{"jobs": {id: {…}}}` or a list)."""
    if not path:
        return [], False
    data = _read_json(path)
    if not isinstance(data, dict):
        return [], False
    jobs = data.get("jobs")
    if isinstance(jobs, dict):
        out = [j for j in jobs.values() if isinstance(j, dict)]
    elif isinstance(jobs, list):
        out = [j for j in jobs if isinstance(j, dict)]
    else:
        return [], True
    return out[:MAX_STORE_RECORDS], True        # bounded read


def _read_cost_files(directory):
    """(files, found) for the per-session cost ledgers: `[(session, rows), …]`."""
    if not directory:
        return [], False
    try:
        names = sorted(os.listdir(directory))
    except OSError:
        return [], False
    names = [n for n in names if n.endswith(".json")]
    out = []
    for name in names[:MAX_STORE_FILES]:        # bounded read
        path = os.path.join(directory, name)
        if not os.path.isfile(path):
            continue
        rows = _read_json(path)
        if isinstance(rows, list):
            out.append((name[:-5],
                        [r for r in rows if isinstance(r, dict)][-MAX_STORE_RECORDS:]))
    return out, True


def _read_tool_events(db_path, limit=MAX_EVENT_ROWS):
    """(rows, found) — the tool-call journal from the events DB, READ-ONLY.

    `tool.result` is the ONE event the harness journals for every tool call's
    outcome (`ok` false = a failed call), so the events DB is the tool-call
    source that exists on EVERY deployment; the per-run step records recorded by
    `harness/record.py` are the alternative, and a deployment may have neither.
    When this store yields rows in the window they ARE the source and the step
    records are NOT added on top (one source per number, never summed). Read
    bounded (`order by ts desc limit`), never writes, never raises.
    """
    if not db_path or not os.path.isfile(db_path):
        return [], False
    import sqlite3
    rows = []
    try:
        conn = sqlite3.connect("file:%s?mode=ro" % db_path, uri=True, timeout=2.0)
        try:
            cur = conn.execute(
                "select ts, data from events where kind = 'tool.result' "
                "order by ts desc limit ?", (int(limit),))
            for ts, data in cur:
                payload = data
                if not isinstance(payload, dict):
                    try:
                        payload = json.loads(data)
                    except (TypeError, ValueError):
                        continue
                if not isinstance(payload, dict):
                    continue
                rows.append({"ts": _num(ts), "session": payload.get("session"),
                             "ok": payload.get("ok")})
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 — a metrics read must never raise
        return [], False
    return rows, True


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


def _norm_status(rec):
    """A record's status, normalised ONCE for every store (strip + lower)."""
    return str(rec.get("status") or "").strip().lower()


def _counts(runs, goals, approvals, harness, cost_files, start, now, jobs=None,
            tool_events=None):
    """The metric subset over already-windowed-record lists (one agent or all).

    `runs`/`goals`/`approvals`/`harness` are record dicts; `cost_files` is a list
    of `(session, rows)`. The window is applied HERE so the same code serves the
    global rollup and each per-agent split.

    TASKS ARE RUNS ONLY: a goal is a different unit and is reported in its own
    `goals` block — adding the two mixed units and double-counted the success
    denominator (evolve.review 2026-12-31). A LATENCY value is taken from a
    TERMINAL run only (completed or failed): a running/abandoned duration is not
    a task time.
    """
    completed = failed = abandoned = running = 0
    durations = []
    for run in runs or ():
        if not _in_window(_run_ts(run), start, now):
            continue
        outcome = str(run.get("outcome") or "").strip().lower()
        in_flight = outcome == _RUNNING or run.get("ended") is None
        if outcome in ABANDONED_OUTCOMES:
            abandoned += 1
        elif in_flight:
            running += 1            # no terminal verdict YET — not abandoned
        elif "failure_cause" in run:
            if run.get("failure_cause") is None:
                completed += 1
            else:
                failed += 1
        if in_flight or outcome in ABANDONED_OUTCOMES:
            continue                # a non-terminal duration is NOT a task latency
        d = _num(run.get("duration_s"))
        if d is not None:
            durations.append(d)

    g_completed = g_abandoned = 0
    for goal in goals or ():
        if not _in_window(_goal_ts(goal), start, now):
            continue
        st = _norm_status(goal)
        if st == _GOAL_COMPLETED:
            g_completed += 1
        elif st in _GOAL_ABANDONED:
            g_abandoned += 1

    raised = approved = denied = pending = 0
    for rec in approvals or ():
        if not _in_window(_num(rec.get("ts")), start, now):
            continue
        st = _norm_status(rec)
        if st != _AUTO_APPROVED:
            raised += 1
        if st == "approved":
            approved += 1
        elif st == "denied":
            denied += 1
        elif st == "pending":
            pending += 1

    j_in = 0
    j_status = {}
    for job in jobs or ():
        if not _in_window(_num(job.get("created")), start, now):
            continue
        j_in += 1
        st = _norm_status(job) or "unknown"
        j_status[st] = j_status.get(st, 0) + 1

    calls = errors = 0
    if tool_events is not None:
        # ONE source per number: the events journal, when it has rows in the
        # window, IS the tool-call source (the step records are not added on top).
        for rec in tool_events:
            if not _in_window(_num(rec.get("ts")), start, now):
                continue
            calls += 1
            if rec.get("ok") is False:
                errors += 1
    else:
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
            "running": running,
            "success_rate": (round(completed / attempted, 4) if attempted else None),
        },
        "goals": {"completed": g_completed, "abandoned": g_abandoned,
                  "success_rate": (round(g_completed / (g_completed + g_abandoned), 4)
                                   if (g_completed + g_abandoned) else None)},
        "jobs": {"in_window": j_in, "by_status": j_status},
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
            return str(val)      # WHOLE: an 8-char cut collided distinct sessions
    return ""


def rollup(runs_dir, goals_dir=None, jobs_file=None, approvals_file=None,
           harness_runs_dir=None, costs_dir=None, events_db=None,
           days=DEFAULT_WINDOW_DAYS, now=None, agent_of=None):
    """The key-success-metrics model over the stores passed in (see the module note).

    Every store is optional: an absent one is reported `found: false` under
    `sources` and its metrics stay `None`/0 where a None is meaningful — never a
    fabricated 0. `days` is the window; `now` (epoch seconds) makes the window
    deterministic for tests. `agent_of` (callable) names the per-agent split.
    `events_db` is the events journal: when it yields tool rows in the window it
    is the tool-call SOURCE and `harness_runs_dir` is not added on top.
    """
    now_val = _num(now)
    now = float(now_val if now_val is not None else time.time())
    days = window_days(days)          # never raises on garbage (review item 4)
    start = now - days * 86400

    runs, runs_found, runs_trunc = _read_dir_json(runs_dir)
    goals, goals_found, goals_trunc = _read_dir_json(goals_dir)
    jobs, jobs_found = _read_jobs(jobs_file)
    approvals, approvals_found = _read_approvals(approvals_file)
    harness, harness_found, harness_trunc = _read_dir_json(harness_runs_dir)
    cost_files, costs_found = _read_cost_files(costs_dir)
    tool_events, events_found = _read_tool_events(events_db)

    def _windowed(records, ts_of):
        return [r for r in records if _in_window(ts_of(r), start, now)]

    # WINDOW FIRST, then bucket: an out-of-window record must never create a
    # per-agent bucket (evolve.review 2026-12-31).
    w_runs = _windowed(runs, _run_ts)
    w_goals = _windowed(goals, _goal_ts)
    w_jobs = _windowed(jobs, lambda j: _num(j.get("created")))
    w_appr = _windowed(approvals, lambda a: _num(a.get("ts")))
    w_harn = _windowed(harness, lambda h: _num(h.get("ts")))
    w_tool = _windowed(tool_events, lambda e: _num(e.get("ts")))
    # ONE tool-call source: the journal when it has rows in the window, else the
    # per-run step records, else nothing (a None rate, never a fabricated 0).
    _tool_src = w_tool if w_tool else None

    overall = _counts(w_runs, w_goals, w_appr, w_harn, cost_files, start, now,
                      jobs=w_jobs, tool_events=_tool_src)

    # Per-agent split: partition the WINDOWED records by label, then reuse `_counts`.
    buckets = {}
    for run in w_runs:
        buckets.setdefault(_label(run, agent_of), {}).setdefault("runs", []).append(run)
    for goal in w_goals:
        buckets.setdefault(_label(goal, agent_of), {}).setdefault("goals", []).append(goal)
    for job in w_jobs:
        buckets.setdefault(_label(job, agent_of), {}).setdefault("jobs", []).append(job)
    for rec in w_appr:
        buckets.setdefault(_label(rec, agent_of), {}).setdefault("approvals", []).append(rec)
    for rec in w_harn:
        buckets.setdefault(_label(rec, agent_of), {}).setdefault("harness", []).append(rec)
    for rec in w_tool:
        buckets.setdefault(_label(rec, agent_of), {}).setdefault("tool_events", []).append(rec)
    for session, rows in cost_files:
        lbl = _label({"session": session}, agent_of)
        buckets.setdefault(lbl, {}).setdefault("cost", []).append((session, rows))
    by_agent = {}
    for lbl, parts in buckets.items():
        if not lbl:
            continue
        by_agent[lbl] = _counts(parts.get("runs") or [], parts.get("goals") or [],
                                parts.get("approvals") or [], parts.get("harness") or [],
                                parts.get("cost") or [], start, now,
                                jobs=parts.get("jobs") or [],
                                tool_events=(parts.get("tool_events") or [])
                                if _tool_src else None)

    # `sources` carries NO filesystem path: this dict is served over HTTP and a
    # store path is host layout, not a metric (evolve.review 2026-12-31).
    sources = {
        "runs": {"found": runs_found, "records": len(w_runs), "truncated": runs_trunc},
        "goals": {"found": goals_found, "records": len(w_goals), "truncated": goals_trunc},
        "jobs": {"found": jobs_found, "records": len(w_jobs)},
        "approvals": {"found": approvals_found, "records": len(w_appr)},
        "harness_runs": {"found": harness_found, "records": len(w_harn),
                         "truncated": harness_trunc},
        "tool_events": {"found": events_found, "records": len(w_tool)},
        "costs": {"found": costs_found,
                  "records": sum(len(_windowed(rows, lambda r: _num(r.get("ts"))))
                                 for _s, rows in cost_files)},
    }
    return {
        "window_days": days,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)),
        "tasks": overall["tasks"],
        "goals": overall["goals"],
        "jobs": overall["jobs"],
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
    lines = ["metrics — window %sd | completed %s | failed %s | abandoned %s | running %s | success %s"
             % (roll.get("window_days"), tasks.get("completed", 0), tasks.get("failed", 0),
                tasks.get("abandoned", 0), tasks.get("running", 0),
                _fmt(tasks.get("success_rate")))]
    goals = roll.get("goals") or {}
    jobs = roll.get("jobs") or {}
    lines.append("  goals (separate unit): completed %s | abandoned %s | rate %s"
                 % (goals.get("completed", 0), goals.get("abandoned", 0),
                    _fmt(goals.get("success_rate"))))
    lines.append("  jobs: in window %d | %s"
                 % (jobs.get("in_window", 0),
                    ", ".join("%s %d" % (k, v)
                              for k, v in sorted((jobs.get("by_status") or {}).items()))
                    or "no status"))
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
