#!/usr/bin/env python3
"""35846d9e0391 — proactive scheduler due jobs budget expiry and run log

WHY: longrun had team jobs (orchestrate/jobs.py) and background jobs
(tools/bgjobs.py) but NO time-based proactive runner: nothing ever fired a
health check or an expiry reminder on its own. This pins the new
`core/scheduler.py` contract:

  1. due_jobs respects interval_minutes and cron_minute_of_day on simulated
     times (never runs twice for the same slot);
  2. the daily interrupt budget: with budget=1 the second `immediate`
     delivery of the day degrades to `telegram_summary` (silent and
     telegram_summary never consume budget);
  3. expiry_watch flags a date inside expiry_warn_days and ignores a far one;
  4. run_due appends one JSONL record per run with the CORRECT
     delivery_effective (temp dir, no real Telegram send, no live data dir).

Deterministic: simulated clocks, temp dirs, a fake health runner injected.

Run: python3 tests/acceptance/35846d9e0391_proactive_scheduler_due_jobs_budget_expiry_and_run_log.py
"""
import datetime as dt
import json
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sched-p3-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.makedirs(os.environ["LONGRUN_DATA_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import scheduler  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _at(day, hh, mm=0):
    return dt.datetime(2026, 1, day, hh, mm)


# ---- 1) due_jobs: interval + minute-of-day, on simulated times -------------
interval_job = {"id": "iv", "kind": "health_check", "interval_minutes": 30,
                "delivery": "silent", "enabled": True}
cron_job = {"id": "daily", "kind": "expiry_watch", "cron_minute_of_day": 480,
            "delivery": "telegram_summary", "enabled": True}
off_job = dict(interval_job, id="off", enabled=False)
jobs = [interval_job, cron_job, off_job]

due = {j["id"] for j in scheduler.due_jobs(_at(5, 9, 0), {}, jobs)}
check("1a a never-run interval job and a past-slot daily job are due",
      due == {"iv", "daily"}, due)
due = {j["id"] for j in scheduler.due_jobs(_at(5, 7, 0), {}, jobs)}
check("1b before the daily slot (08:00) only the interval job is due",
      due == {"iv"}, due)
last = {_at(5, 9, 0).timestamp(): None}
state = {"iv": _at(5, 9, 0).timestamp(), "daily": _at(5, 9, 0).timestamp()}
due = {j["id"] for j in scheduler.due_jobs(_at(5, 9, 15), state, jobs)}
check("1c 15 min later nothing is due (interval not elapsed, slot already run)",
      due == set(), due)
due = {j["id"] for j in scheduler.due_jobs(_at(5, 9, 31), state, jobs)}
check("1d 31 min later only the interval job is due again", due == {"iv"}, due)
due = {j["id"] for j in scheduler.due_jobs(_at(6, 9, 0), state, jobs)}
check("1e next day the daily job is due again", due == {"iv", "daily"}, due)

# ---- 2) interrupt budget ----------------------------------------------------
check("2a the first immediate of the day is allowed",
      scheduler.delivery_allowed("immediate", 1, 0) is True)
check("2b with budget=1 the second immediate is refused",
      scheduler.delivery_allowed("immediate", 1, 1) is False)
check("2c telegram_summary and silent never consume the budget",
      scheduler.delivery_allowed("telegram_summary", 1, 99) is True
      and scheduler.delivery_allowed("silent", 0, 99) is True)
eff, consumed = scheduler.resolve_delivery("immediate", 1, 1)
check("2d an over-budget immediate degrades to telegram_summary, unconsumed",
      eff == "telegram_summary" and consumed is False, (eff, consumed))
eff, consumed = scheduler.resolve_delivery("immediate", 1, 0)
check("2e an in-budget immediate stays immediate and consumes one",
      eff == "immediate" and consumed is True, (eff, consumed))

# ---- 3) expiry_watch ---------------------------------------------------------
cfg = {"expiry_warn_days": 7,
       "watch": [{"label": "domain example", "date": "2026-01-10"},
                 {"label": "far cert", "date": "2026-06-01"},
                 {"label": "gone", "date": "2025-12-20"}]}
summary, hits = scheduler.run_expiry_watch(cfg, _at(5, 9, 0))
labels = {h["label"] for h in hits}
check("3a expiry_watch flags the date within warn days and the overdue one",
      labels == {"domain example", "gone"}, hits)
check("3b the far date is ignored and named nowhere in the summary",
      "far cert" not in summary and "domain example" in summary, summary)

# ---- 4) run_due writes the JSONL record with the effective delivery --------
runs = os.path.join(TMP, "scheduler_runs.jsonl")
state_p = os.path.join(TMP, "scheduler_state.json")
cfg2 = {"enabled": True, "tick_seconds": 60, "interrupt_budget_per_day": 1,
        "expiry_warn_days": 7, "watch": [],
        "jobs": [{"id": "hc", "kind": "health_check", "interval_minutes": 30,
                  "delivery": "silent", "enabled": True},
                 {"id": "ping", "kind": "health_check", "interval_minutes": 30,
                  "delivery": "immediate", "enabled": True},
                 {"id": "ping2", "kind": "health_check", "interval_minutes": 30,
                  "delivery": "immediate", "enabled": True}]}
fake_health = lambda c: "errors=0 warnings=1 info=2"  # noqa: E731
records = scheduler.run_due(_at(5, 9, 0), config=cfg2, runs_path=runs,
                            state_path=state_p, health_runner=fake_health,
                            sender=lambda text: True)
check("4a run_due ran all three due jobs", len(records) == 3, records)
with open(runs, encoding="utf-8") as f:
    lines = [json.loads(x) for x in f if x.strip()]
check("4b one JSONL record per run, with the required fields",
      len(lines) == 3 and all(
          {"ts", "job_id", "kind", "delivery_requested",
           "delivery_effective", "ok", "summary"} <= set(r) for r in lines),
      lines)
by_id = {r["job_id"]: r for r in lines}
check("4c silent stays silent; the health summary is recorded",
      by_id["hc"]["delivery_effective"] == "silent"
      and by_id["hc"]["ok"] is True
      and "warnings=1" in by_id["hc"]["summary"], by_id.get("hc"))
check("4d budget=1: first immediate consumes, second degrades in the record",
      by_id["ping"]["delivery_requested"] == "immediate"
      and by_id["ping2"]["delivery_effective"] == "telegram_summary",
      by_id)
again = scheduler.run_due(_at(5, 9, 5), config=cfg2, runs_path=runs,
                          state_path=state_p, health_runner=fake_health)
check("4e state persisted: nothing is due 5 minutes later", again == [], again)
off = scheduler.run_due(_at(5, 10, 0), config=dict(cfg2, enabled=False),
                        runs_path=runs, state_path=state_p,
                        health_runner=fake_health)
check("4f a disabled scheduler runs nothing", off == [], off)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
