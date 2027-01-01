#!/usr/bin/env python3
"""92f443cda620 — the architect STATELESS wipe drops the transcript-derived ctx meter state.

WHY (measured 2027-01-01, operator: "more than 100k context" on an EMPTY chat, and the
rail icon disagreeing with the selected chat's meter): `architect.reset_stateless_session`
emptied `messages`/`tool_cards`/`injects` but kept `sess["ctx"]` — the turn-end
snapshot of the DELETED transcript (tokens_used 111840, 2.5h older than messages[0].ts).
`/api/context` falls back to that snapshot whenever the router's real-token register is
empty (a fresh process, i.e. right after a restart), so the empty chat reported the
snapshot's number and the rail row carried it too.

CLASS, not instance: the reset hand-rolled its own field list instead of reusing ONE
wipe, so every field added later was forgotten there. All three transcript-changing
paths (clear_session, the stateless reset, compaction) now share ONE owner for the
meter half (`stores.forget_meter_state`), which drops the persisted snapshot, the rail
backfill AND the router's real-token register together.

PIN (behavioural — it RUNS the wipe): after `reset_stateless_session()` on a session
carrying a stale snapshot, and with the in-memory real-token register empty (a restart),
the live meter measures the EMPTY transcript (its own estimate), never the pre-wipe
snapshot; the persisted document, the rail row and the real register carry none of it.

Run: python3 tests/acceptance/92f443cda620_architect_stateless_wipe_drops_the_transcript_derived_context_meter_state_so_an_empty_chat_measures_empty.py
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
          + ((" :: " + str(detail)[:400]) if detail and not ok else ""))


TMP = tempfile.mkdtemp(prefix="pin-stateless-wipe-meter-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR",
           "GRAPH_DIR", "ROLES_DIR", "COSTS_DIR", "THREADS_DIR",
           "WORKSPACES_ROOT"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
os.environ["LONGRUN_TEAMS_FILE"] = os.path.join(TMP, "teams.json")
# the rail backfill worker would race this measurement in a unit test
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server  # noqa: E402,F401 — import order (agent cycle)
from longrun.core import httpapi  # noqa: E402
from longrun.agent import architect  # noqa: E402
from longrun.memory import stores  # noqa: E402
from longrun.util.tracing import (forget_real_tokens, real_prompt_tokens,  # noqa: E402
                                  set_real_tokens)

SID = architect.ARCHITECT_SESSION_ID
stores._ctx_backfill_request = lambda sid, st=None: None  # no worker here

sess = architect.ensure_system_session()
check("setup: the architect session exists in the isolated store",
      sess.get("id") == SID, sess.get("id"))

# ---- the state the defect left behind: a transcript plus its turn-end snapshot ----
budget = httpapi.context_budget(httpapi.resolve_ctx_model(sess, None))
stale_tokens = int(budget * 0.9)          # the 111840-style "more than 100k" number
now = time.time()
sess["messages"] = [{"role": "user", "content": "recent", "ts": now},
                    {"role": "assistant", "content": "ok", "ts": now + 1}]
sess["ctx"] = {"tokens_used": stale_tokens, "budget_tokens": budget,
               "pct": round(stale_tokens / budget * 100, 1), "model": None,
               "at": now - 9000.0}      # 2.5h older than the transcript
stores.save_session(sess)
stores.remember_ctx(SID, {"available": True, "pct": 90.0,
                          "tokens_used": stale_tokens, "budget_tokens": budget})
set_real_tokens(SID, prompt=stale_tokens, cached=0)

# a fresh process after a restart: the router's real register is EMPTY, so
# `/api/context` falls back to the persisted snapshot (httpapi.context_usage).
forget_real_tokens(SID)
before = httpapi.context_usage(SID)
check("A0 baseline: the stale snapshot is what the meter serves before the wipe",
      before.get("tokens_used") == stale_tokens and before.get("source") == "model",
      {k: before.get(k) for k in ("tokens_used", "source", "estimate_tokens_used")})

# the register is filled again right before the wipe, so the check below sees the
# wipe itself drop it (and not the forget_real_tokens above).
set_real_tokens(SID, prompt=stale_tokens, cached=0)

# ---- RUN the stateless wipe -------------------------------------------------
architect.reset_stateless_session()

bare = stores.load_session(SID)
check("B1 the stateless wipe empties the transcript",
      bare.get("messages") == [] and bare.get("tool_cards") == []
      and bare.get("injects") == [],
      {k: bare.get(k) for k in ("messages", "tool_cards", "injects")})
check("B2 the transcript-derived snapshot is dropped with the transcript",
      "ctx" not in bare, "ctx=%r" % (bare.get("ctx"),))
check("B3 the router's real-token register is dropped too",
      real_prompt_tokens(SID) is None, real_prompt_tokens(SID))

# THE USER-VISIBLE OUTCOME: the meter of the just-wiped session measures the
# EMPTY transcript, not the snapshot of the one that was deleted.
after = httpapi.context_usage(SID)
check("C1 the live meter no longer serves the pre-wipe snapshot",
      after.get("tokens_used") != stale_tokens,
      {k: after.get(k) for k in ("tokens_used", "pct", "source")})
check("C2 the live meter falls back to its own estimate of the empty transcript",
      after.get("source") == "estimate"
      and after.get("tokens_used") == after.get("estimate_tokens_used")
      and "real_tokens_used" not in after,
      {k: after.get(k) for k in ("tokens_used", "pct", "source",
                                 "estimate_tokens_used", "real_tokens_used")})
check("C3 the empty chat does not read as 90% full",
      (after.get("pct") or 0.0) < 50.0, after.get("pct"))

# the rail row of the same session must agree with the live meter (no stale number)
row = stores._session_summary_row(stores.load_session(SID)) or {}
check("D1 the rail row carries no stale saturation after the stateless wipe",
      row.get("ctx_pct") is None and row.get("ctx_tokens") is None,
      {k: row.get(k) for k in ("ctx_pct", "ctx_tokens")})
with stores._CTX_BACKFILL_LOCK:
    check("D2 the in-memory rail backfill for the wiped session is gone",
          SID not in stores._CTX_BACKFILL and SID not in stores._CTX_BACKFILL_TRIED)

print("---")
print("92f443cda620: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
