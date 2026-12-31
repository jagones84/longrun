#!/usr/bin/env python3
"""54f4ce6be52b — rail and composer context rings share ONE numerator.

Operator, 2027-01-01: the two circular context icons disagreed on the same
chat (44% in one, 54% in the other) and swapped when entering/leaving it.

Measured cause (2026-01-01, python.run over the live store): the composer
ring reads `/api/context` LIVE (`httpapi.context_usage`), whose numerator is
`max(local estimate, real_prompt_tokens(sid))`. `real_prompt_tokens` is an
in-memory register filled only by a turn in THIS process — after a restart
it is empty, so the live numerator collapses to the chars/4 local estimate.
The rail row instead serves the turn-end snapshot persisted in
`sess["ctx"]` (the provider's REAL prompt tokens). Same file, same budget,
two numerators: estimate/reality measured 0.65-0.87 across the store
(44/54 = 0.815 for the reported chat).

Contract:
  A) with no in-memory real value, `context_usage` falls back to the
     persisted `sess["ctx"].tokens_used` (the rail's numerator) when it is
     larger than the local estimate — one chat, one number;
  B) a snapshot older than the last compaction is NEVER used (it describes
     a transcript that no longer exists — the same rule the rail applies);
  C) an in-memory real value still wins over both;
  D) the composer's live repaint updates EVERY rail copy of the active row
     (`querySelectorAll`), not only the first in document order.

Run: python3 tests/acceptance/54f4ce6be52b_rail_and_composer_context_rings_share_one_persisted_numerator.py
"""
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


TMP = tempfile.mkdtemp(prefix="sf-ctxnumerator-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR",
           "GRAPH_DIR", "ROLES_DIR", "COSTS_DIR", "THREADS_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server  # noqa: E402,F401 — import order (agent cycle)
from longrun.core import httpapi  # noqa: E402
from longrun.memory import stores  # noqa: E402
from longrun.util.tracing import forget_real_tokens, set_real_tokens  # noqa: E402

SID = "ctxnumerator01"
stores._ctx_backfill_request = lambda sid, st=None: None  # no worker in a unit test

sess0 = {"id": SID, "title": "numerator", "created": 1.0,
         "messages": [{"role": "user", "content": "hi"}]}
budget = httpapi.context_budget(httpapi.resolve_ctx_model(sess0, None))
persisted_tokens = budget // 2
expected_pct = round(persisted_tokens / budget * 100, 1) if budget else 0.0
ctx_at = time.time()
sess0["ctx"] = {"tokens_used": persisted_tokens, "budget_tokens": budget,
                "pct": expected_pct, "model": None, "at": ctx_at}
stores.save_session(sess0)
forget_real_tokens(SID)  # a fresh process after a restart: register empty

row = next((r for r in stores.list_sessions() if r.get("id") == SID), {})
check("A0 the rail row serves the persisted numerator",
      row.get("ctx_tokens") == persisted_tokens and row.get("ctx_pct") == expected_pct, row)

u = httpapi.context_usage(SID)
check("A1 live meter uses the persisted numerator when no real value is in memory",
      u.get("tokens_used") == persisted_tokens and u.get("pct") == expected_pct,
      {k: u.get(k) for k in ("tokens_used", "pct", "estimate_tokens_used", "source")})

set_real_tokens(SID, prompt=persisted_tokens + 10000)
u2 = httpapi.context_usage(SID)
check("C1 an in-memory real value still wins over the persisted snapshot",
      u2.get("tokens_used") == persisted_tokens + 10000, u2.get("tokens_used"))
forget_real_tokens(SID)

doc = stores.load_session(SID)
doc["compaction"] = {"ts": ctx_at + 100.0, "tokens_before": persisted_tokens,
                     "tokens_after": 1000, "shrank": True}
stores.save_session(doc)
u3 = httpapi.context_usage(SID)
check("B1 a pre-compaction snapshot is never the live numerator",
      u3.get("tokens_used") == u3.get("estimate_tokens_used")
      and u3.get("tokens_used") != persisted_tokens,
      {k: u3.get(k) for k in ("tokens_used", "estimate_tokens_used", "pct")})

# ---- D. the repaint reaches every rail copy of the active row -------------
with open(os.path.join(REPO, "webui", "assets", "app", "09-sessions.js"),
          encoding="utf-8") as _f:
    _js = _f.read()
check("D1 _repaintCtx repaints ALL copies (querySelectorAll), not the first",
      "querySelectorAll('.sess[data-sid=\"" in _js
      and "_rows.forEach" in _js
      and "_pill.outerHTML = _html" in _js)

print("---")
print("54f4ce6be52b: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
