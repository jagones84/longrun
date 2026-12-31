"""Proactive time-based scheduler (gap P3) — the runner that fires on its own.

longrun already had TEAM jobs (`orchestrate/jobs.py`: a goal + an assignee's
org subtree) and BACKGROUND jobs (`tools/bgjobs.py`: one shell command's
lifecycle). Neither is a CLOCK: nothing ever ran a health check or an expiry
reminder because the time had come. This module is that clock, and nothing
else — it dispatches no work of its own, it only fires the two read-only
kinds below and records what it did.

Two layers, kept apart so the policy is testable without a clock or a disk:

  * PURE — `due_jobs(now, state, jobs)`, `delivery_allowed(cls, budget, used)`,
    `resolve_delivery(requested, budget, used)`: simulated times in, decisions
    out. No IO, no imports of the rest of the harness.
  * EXECUTION — `run_due(now, ...)`: loads the merged config, runs the due
    jobs, appends one record per run to `DATA_DIR/scheduler_runs.jsonl`
    (`{ts, job_id, kind, delivery_requested, delivery_effective, ok, summary}`)
    and persists the last-run state to `DATA_DIR/scheduler_state.json`.

Delivery classes and the INTERRUPT BUDGET: `immediate` is the only class that
may interrupt the operator, so it is the only one that spends the daily
budget (`interrupt_budget_per_day`). Past the budget an `immediate` DEGRADES
to `telegram_summary` and the record says so. `telegram_summary` and `silent`
never consume budget.

Telegram sending: there is NO reusable operator sender in
`core/telegram/` — the only client (`channel._client`) is private and bound
to the channel's own session/poller, so reaching for it from here would be a
private cross-module reach (and the guardrail counts those). Until the
integrator exposes a public `telegram.notify_operator(text)`, a telegram
delivery that cannot be sent is recorded with
`delivery_effective="logged"` and a note — visible, never silent.

Config: `config/scheduler.yaml` (shipped) merged key-by-key with the
gitignored `config/scheduler.local.yaml` overlay — the same pattern as
compaction/providers. The scalar knobs are Settings form fields
(`core/settings.py`, section `scheduler`); the `jobs`/`watch` LISTS stay in
the YAML by design (a list of jobs is a document, not a form).

Lifecycle: `start_scheduler()` / `stop_scheduler()` are idempotent and are
the ONLY entry points a server needs. Recommended hookup (integrator):
call `start_scheduler()` next to `telegram.start()` at server boot and
`stop_scheduler()` in `core/shutdown.py`'s teardown — this module never
starts itself on import.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import threading

from longrun.util import paths

log = logging.getLogger("longrun.scheduler")

CONFIG_DIR = os.path.join(paths.REPO_ROOT, "config")
SHIPPED_PATH = os.path.join(CONFIG_DIR, "scheduler.yaml")
LOCAL_PATH = paths.config_overlay_path(CONFIG_DIR, "scheduler.local.yaml")
RUNS_PATH = os.path.join(paths.DATA_DIR, "scheduler_runs.jsonl")
STATE_PATH = os.path.join(paths.DATA_DIR, "scheduler_state.json")

DEFAULTS = {
    "enabled": True,
    "tick_seconds": 60,
    "interrupt_budget_per_day": 3,
    "expiry_warn_days": 7,
    "jobs": [],
    "watch": [],
}

_CACHE = {"key": None, "data": None}
_THREAD = None
_STOP = threading.Event()


# ------------------------------------------------------------------ config --
def _read_yaml(path):
    """One YAML file as a dict ({} when absent or unparseable)."""
    if not os.path.isfile(path):
        return {}
    try:
        import yaml
        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    except Exception:  # noqa: BLE001 — a broken overlay must not kill the clock
        log.warning("scheduler: cannot parse %s; ignoring it", path)
        return {}
    return data if isinstance(data, dict) else {}


def _merge(base, override):
    out = dict(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def load_config(force=False):
    """The effective scheduler config: DEFAULTS <- shipped <- local overlay."""
    try:
        key = tuple((p, os.stat(p).st_mtime_ns) if os.path.isfile(p) else (p, 0)
                    for p in (SHIPPED_PATH, LOCAL_PATH))
    except OSError:
        key = None
    if not force and _CACHE["key"] == key and _CACHE["data"] is not None:
        return _CACHE["data"]
    data = _merge(_merge(dict(DEFAULTS), _read_yaml(SHIPPED_PATH)),
                  _read_yaml(LOCAL_PATH))
    _CACHE.update(key=key, data=data)
    return data


def reload():
    """Drop the cache (the Settings save hook calls this)."""
    return load_config(force=True)


# -------------------------------------------------------------- pure policy --
def _last_run(state, job_id):
    """Last-run epoch for one job (state values may be epoch or ISO strings)."""
    raw = (state or {}).get(job_id)
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    try:
        return dt.datetime.fromisoformat(str(raw)).timestamp()
    except ValueError:
        return None


def job_due(job, now, state):
    """True when `job` should fire at `now` given the last-run `state`."""
    if not job.get("enabled", True):
        return False
    last = _last_run(state, str(job.get("id") or ""))
    if job.get("cron_minute_of_day") is not None:
        try:
            minute = int(job["cron_minute_of_day"])
        except (TypeError, ValueError):
            return False
        if now.hour * 60 + now.minute < minute:
            return False  # today's slot has not arrived yet
        if last is None:
            return True
        last_dt = dt.datetime.fromtimestamp(last)
        slot = now.replace(hour=minute // 60, minute=minute % 60,
                           second=0, microsecond=0)
        return last_dt < slot  # already ran for today's slot?
    if job.get("interval_minutes") is not None:
        try:
            step = float(job["interval_minutes"]) * 60.0
        except (TypeError, ValueError):
            return False
        return last is None or now.timestamp() - last >= step
    return False  # a job with no schedule is a typo, not an always-on job


def due_jobs(now, state, jobs=None):
    """The enabled jobs due at `now` (defaults to the configured job list)."""
    if jobs is None:
        jobs = load_config().get("jobs") or []
    return [j for j in jobs if isinstance(j, dict) and job_due(j, now, state)]


def delivery_allowed(delivery_class, budget, used_today):
    """True when a delivery of this class may go out today.

    Only `immediate` spends the interrupt budget; the other classes are
    always allowed (they never interrupt).
    """
    if delivery_class != "immediate":
        return True
    return int(used_today) < int(budget)


def resolve_delivery(requested, budget, used_today):
    """-> (delivery_effective, consumed_budget) for one requested delivery."""
    cls = requested if requested in ("silent", "telegram_summary",
                                     "immediate") else "silent"
    if cls == "immediate":
        if delivery_allowed(cls, budget, used_today):
            return "immediate", True
        return "telegram_summary", False  # degraded, and the record says so
    return cls, False


# ------------------------------------------------------------------- kinds --
def run_health_check(config):
    """diagnostics.run_cadence() -> one-line error/warning counts.

    Routes through `diagnostics.run_cadence` (not a bare `collect()`) so this
    periodic trigger ALSO lands the fresh report in the ONE last-good cache the
    next turn's `queue_active_issue_notes` reads — a WARNING found here reaches
    the model as a `[harness]` note instead of being dropped in the run log.
    """
    from longrun.core import diagnostics
    report = diagnostics.run_cadence(reason="scheduler")
    s = report.get("summary") or {}
    return "errors=%s warnings=%s info=%s" % (
        s.get("errors", 0), s.get("warnings", 0), s.get("info", 0))


def run_expiry_watch(config, now):
    """-> (summary, hits): watch entries due within `expiry_warn_days`.

    Overdue entries (negative days left) are hits too — an expired thing the
    operator has not renewed is exactly what this job exists to surface.
    """
    try:
        warn = int(config.get("expiry_warn_days", 7))
    except (TypeError, ValueError):
        warn = 7
    hits = []
    for entry in config.get("watch") or []:
        if not isinstance(entry, dict):
            continue
        try:
            when = dt.date.fromisoformat(str(entry.get("date") or ""))
        except ValueError:
            continue
        days = (when - now.date()).days
        if days <= warn:
            hits.append({"label": str(entry.get("label") or when.isoformat()),
                         "date": when.isoformat(), "days_left": days})
    if not hits:
        return "no expiries within %d days" % warn, hits
    summary = "; ".join(
        "%s on %s (%s)" % (h["label"], h["date"],
                           "overdue by %dd" % -h["days_left"] if h["days_left"] < 0
                           else "in %dd" % h["days_left"])
        for h in hits)
    return summary, hits


def execute_job(job, config, now, health_runner=None):
    """Run one job's kind -> (ok, summary). Read-only kinds only."""
    kind = str(job.get("kind") or "")
    if kind == "health_check":
        runner = health_runner or run_health_check
        return True, str(runner(config))
    if kind == "expiry_watch":
        summary, _hits = run_expiry_watch(config, now)
        return True, summary
    return False, "unknown kind: %r" % kind


# --------------------------------------------------------------- execution --
def _load_state(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_state(path, state):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=1, sort_keys=True)
    os.replace(tmp, path)


def _immediate_used_today(runs_path, now):
    """How many `immediate` deliveries already went out on `now`'s date."""
    used = 0
    try:
        with open(runs_path, encoding="utf-8") as f:
            for line in f:
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if rec.get("delivery_effective") != "immediate":
                    continue
                try:
                    ts = dt.datetime.fromisoformat(str(rec.get("ts") or ""))
                except ValueError:
                    continue
                if ts.date() == now.date():
                    used += 1
    except OSError:
        return 0
    return used


def _default_sender(text):
    """Telegram send to the operator via the channel's public surface.

    `telegram.notify_operator` (gap P3 wiring) returns False when telegram
    is not configured or nobody is paired; the caller then records the
    delivery as `logged` — a delivery class never silently pretends.
    """
    try:
        from longrun.core import telegram
        return bool(telegram.notify_operator(text))
    except Exception:  # noqa: BLE001 - delivery must never kill the run
        return False


def _deliver(effective, summary, sender):
    """-> (delivery_effective, note): actually attempt a non-silent delivery."""
    if effective == "silent":
        return "silent", ""
    send = sender or _default_sender
    try:
        if send(summary):
            return effective, ""
    except Exception as e:  # noqa: BLE001 — a failed send must not kill the run
        return "logged", "telegram send failed: %s" % e
    return "logged", "no telegram sender available; logged only"


def summary(runs_path=None):
    """Diagnostics surface: config state + recent run records. Nothing
    beyond job ids and delivery classes ever leaves the run log."""
    cfg = load_config()
    runs = []
    path = runs_path or RUNS_PATH
    try:
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                for ln in f:
                    ln = ln.strip()
                    if ln:
                        try:
                            runs.append(json.loads(ln))
                        except ValueError:
                            continue
    except OSError:
        runs = []
    return {"enabled": bool(cfg.get("enabled")),
            "jobs": len(cfg.get("jobs") or []),
            "runs_total": len(runs), "last_runs": runs[-5:]}


def run_due(now=None, config=None, runs_path=None, state_path=None,
            health_runner=None, sender=None):
    """Run every due job once, append the JSONL records, persist the state.

    Returns the list of records written (empty when disabled or none due).
    Never raises on a single job: a failing kind is recorded with ok=False.
    """
    now = now or dt.datetime.now()
    cfg = config if config is not None else load_config()
    if not cfg.get("enabled", True):
        return []
    runs_path = runs_path or RUNS_PATH
    state_path = state_path or STATE_PATH
    state = _load_state(state_path)
    budget = cfg.get("interrupt_budget_per_day", 3)
    used = _immediate_used_today(runs_path, now)
    records = []
    for job in due_jobs(now, state, cfg.get("jobs") or []):
        requested = str(job.get("delivery") or "silent")
        effective, consumed = resolve_delivery(requested, budget, used)
        if consumed:
            used += 1
        try:
            ok, summary = execute_job(job, cfg, now, health_runner)
        except Exception as e:  # noqa: BLE001 — record it, keep the clock alive
            ok, summary = False, "%s: %s" % (type(e).__name__, e)
        effective, note = _deliver(effective, summary, sender)
        rec = {"ts": now.isoformat(timespec="seconds"),
               "job_id": str(job.get("id") or ""),
               "kind": str(job.get("kind") or ""),
               "delivery_requested": requested,
               "delivery_effective": effective,
               "ok": bool(ok), "summary": summary}
        if note:
            rec["note"] = note
        if effective != requested and requested == "immediate":
            rec.setdefault("note", "interrupt budget exhausted; degraded")
        records.append(rec)
        state[rec["job_id"]] = now.timestamp()
    if records:
        os.makedirs(os.path.dirname(runs_path) or ".", exist_ok=True)
        with open(runs_path, "a", encoding="utf-8") as f:
            for rec in records:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        _save_state(state_path, state)
    return records


# --------------------------------------------------------------- tick loop --
def _loop():
    while not _STOP.is_set():
        try:
            run_due()
        except Exception:  # noqa: BLE001 — the loop must survive a bad tick
            log.exception("scheduler: tick failed")
        try:
            tick = float(load_config().get("tick_seconds", 60) or 60)
        except (TypeError, ValueError):
            tick = 60.0
        _STOP.wait(max(5.0, tick))


def start_scheduler():
    """Start the tick thread (idempotent). Returns True when running."""
    global _THREAD
    if _THREAD is not None and _THREAD.is_alive():
        return True
    if not load_config().get("enabled", True):
        return False
    _STOP.clear()
    _THREAD = threading.Thread(target=_loop, name="longrun-scheduler",
                               daemon=True)
    _THREAD.start()
    return True


def stop_scheduler():
    """Stop the tick thread (idempotent)."""
    global _THREAD
    _STOP.set()
    thread, _THREAD = _THREAD, None
    if thread is not None:
        thread.join(timeout=5)
    return True
