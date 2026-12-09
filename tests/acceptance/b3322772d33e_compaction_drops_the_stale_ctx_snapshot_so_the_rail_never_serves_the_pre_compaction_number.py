#!/usr/bin/env python3
"""b3322772d33e — compaction drops the stale ctx snapshot; the rail never serves it.

Measured live (2026-12-10, operator): session `Git_merger` showed 66% in the
left rail while its transcript measured 2% — clicking the session corrected it.
`sess-x.json` proved the chain: turn-end `ctx` (66.3%, 173854 tok) predated a
MANUAL compaction (407 msgs / 114k -> 16 msgs / 8.6k tokens); `compact_session`
rewrote the transcript but left `sess["ctx"]` at the old number, so every rail
row served the lie — worst after a restart, when the in-memory backfill is
empty and the row falls back to the file value.

Contract:
  A) `_session_summary_row` drops a persisted `ctx` older than the session's
     `compaction.ts` (heals files compacted by older code too);
  B) a `ctx` written AFTER the compaction is still served (fresh turns keep
     their number across restarts);
  C) `forget_ctx` clears the in-memory snapshot so the next list recomputes.

Deterministic: temp stores, no model, no network.
Run: python3 tests/acceptance/b3322772d33e_compaction_drops_the_stale_ctx_snapshot_so_the_rail_never_serves_the_pre_compaction_number.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-ctxstale-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR",
           "GRAPH_DIR", "ROLES_DIR", "COSTS_DIR", "THREADS_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server  # noqa: E402,F401 — import order (agent cycle)
from longrun.memory import stores  # noqa: E402

results = []
SID = "ctxstale0001"


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail else ""))


def seed(ctx=None, compaction=None):
    doc = {"id": SID, "title": "stale", "created": 1.0,
           "messages": [{"role": "user", "content": "hi"}]}
    if ctx is not None:
        doc["ctx"] = ctx
    if compaction is not None:
        doc["compaction"] = compaction
    stores.save_session(doc)
    return stores.load_session(SID)


# A — the sess-x shape: ctx (at=100) predates the manual compaction (ts=200)
doc = seed(ctx={"tokens_used": 173854, "budget_tokens": 262144, "pct": 66.3,
                "model": "fake:m", "at": 100.0},
           compaction={"origin": "manual", "tokens_before": 114029,
                       "tokens_after": 8659, "ts": 200.0})
row = stores._session_summary_row(doc)
check("A1 a ctx snapshot older than the compaction record is dropped",
      row.get("ctx_pct") is None and row.get("ctx_tokens") is None
      and row.get("ctx_budget") is None, row)
check("A2 the rail row carries no number (hidden placeholder, not 66%)",
      row.get("ctx_pct") is None, row.get("ctx_pct"))

# B — a turn that ran AFTER the compaction rewrites ctx (at=300 > ts=200)
doc2 = seed(ctx={"tokens_used": 5000, "budget_tokens": 262144, "pct": 1.9,
                 "model": "fake:m", "at": 300.0},
            compaction={"origin": "manual", "tokens_before": 114029,
                        "tokens_after": 8659, "ts": 200.0})
row2 = stores._session_summary_row(doc2)
check("B1 a ctx snapshot newer than the compaction record is served",
      row2.get("ctx_pct") == 1.9 and row2.get("ctx_tokens") == 5000, row2)

# C — forgetting the in-memory snapshot forces a recompute, never the old number
stores._CTX_BACKFILL[SID] = {"pct": 66.3, "tokens_used": 173854,
                             "budget_tokens": 262144, "stamp": None}
stores.forget_ctx(SID)
check("C1 forget_ctx clears the rail snapshot",
      SID not in stores._CTX_BACKFILL and SID not in stores._CTX_BACKFILL_TRIED,
      {k: v for k, v in stores._CTX_BACKFILL.items() if k == SID})

print("---")
ok = sum(results)
print("b3322772d33e: %d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
