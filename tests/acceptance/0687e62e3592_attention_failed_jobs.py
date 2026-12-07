#!/usr/bin/env python3
"""0687e62e3592 — the "what needs me" inbox covers a FAILED durable team job.

Measured live: 7 durable jobs sat in `error`/`partial` while `/api/orbit/attention`
listed ZERO job failures (only `blocked_session`) — the inbox read the in-memory
Orbit dispatch ledger (`failed_run`) but never the durable team-job registry
(`orchestrate/jobs.py` JOBS). A failed team job is exactly what needs a human, so it
is now a source: `job_failed` (high, status `error`) and `job_partial` (medium).

Contract pinned here:
  * `AttentionFeed` reads the durable registry via `durable_jobs_provider` (a THIRD,
    optional constructor arg — default `[]`, so old callers are unchanged);
  * an `error` job → a `job_failed`/high item; a `partial` job → `job_partial`/medium;
    `done`/`running`/`blocked` jobs are NOT items;
  * the item id is `job:<JID>` and `ref.job` = the JID;
  * `SOURCES` lists both new kinds;
  * the drain (`DecisionQueue.resolve`) retries a `job:<JID>` item through the same
    callback (`JOBS.dispatch`).

Deterministic: no model, no server, no network.
Run: python3 tests/acceptance/0687e62e3592_attention_failed_jobs.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1492-")
os.environ["LONGRUN_DECISIONS_FILE"] = os.path.join(TMP, "orbit_decisions.json")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.orbit.attention import AttentionFeed     # noqa: E402
from longrun.orbit.decisions import DecisionQueue     # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


class _Reg:
    def list(self):
        return {"sessions": []}


JOBS = [
    {"id": "J60", "status": "error", "aim": "ship the docs site", "error": "subjob J60.1 failed",
     "coordinator": "A9", "created": 10.0, "ended": 20.0},
    {"id": "J47", "status": "partial", "aim": "multi step", "coordinator": "A9", "created": 11.0},
    {"id": "J1", "status": "done", "aim": "ok", "created": 1.0},
    {"id": "J2", "status": "running", "aim": "go", "created": 2.0},
    {"id": "J3", "status": "blocked", "aim": "wait", "created": 3.0},
]
feed = AttentionFeed(_Reg(), lambda: [], lambda: JOBS)
snap = feed.snapshot()
by = {i["id"]: i for i in snap["items"]}

# ---- A) the durable job source ---------------------------------------------
check("A1 an `error` job is a job_failed / high item",
      by.get("job:J60", {}).get("kind") == "job_failed"
      and by.get("job:J60", {}).get("severity") == "high", by.get("job:J60"))
check("A2 a `partial` job is a job_partial / medium item",
      by.get("job:J47", {}).get("kind") == "job_partial"
      and by.get("job:J47", {}).get("severity") == "medium", by.get("job:J47"))
check("A3 done / running / blocked jobs are NOT items",
      "job:J1" not in by and "job:J2" not in by and "job:J3" not in by, sorted(by))
check("A4 the item carries ref.job and the coordinator session",
      by.get("job:J60", {}).get("ref", {}).get("job") == "J60"
      and by.get("job:J60", {}).get("session") == "A9", by.get("job:J60"))
check("A5 the error text rides the detail",
      "J60.1 failed" in by.get("job:J60", {}).get("detail", ""), by.get("job:J60"))
check("A6 SOURCES names both new kinds",
      snap["sources"] == ["approval", "failed_run", "blocked_session",
                          "budget_alert", "job_failed", "job_partial"], snap["sources"])

# ---- B) the default provider keeps old callers working ----------------------
f2 = AttentionFeed(_Reg(), lambda: [])
check("B1 no durable provider → no job items (back-compat)",
      not [i for i in f2.snapshot()["items"] if i["kind"].startswith("job_")])

# ---- C) the drain retries a durable job ------------------------------------
_calls = []


def _retry(ref):
    _calls.append(ref)
    return {"ok": True}


q = DecisionQueue(feed, _retry)
r = q.resolve("job:J60", "retry")
check("C1 resolve('job:J60','retry') calls the retry callback with the JID",
      r.get("ok") is True and _calls == ["J60"], (r, _calls))
bad = DecisionQueue(feed, _retry).resolve("opentodos:s1", "retry")
check("C2 retry is still refused for a non-job kind",
      bad.get("ok") is False, bad)

print("\n%d/%d passed" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
