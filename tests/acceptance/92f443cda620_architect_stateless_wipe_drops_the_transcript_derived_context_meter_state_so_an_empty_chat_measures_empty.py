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

SECOND ARM (case E, 2027-01-01, events.db): the same snapshot came BACK after a
`session.cleared` — the aborted turn's pre-clear snapshot is saved afterwards and
`save_session`'s stale branch emptied the transcript but wrote the old `ctx` back.
Case E clears a session, then saves a PRE-clear in-memory snapshot, and asserts no
ctx / real-token / rail number survives.

Run: python3 tests/acceptance/92f443cda620_architect_stateless_wipe_drops_the_transcript_derived_context_meter_state_so_an_empty_chat_measures_empty.py
"""
import json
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


def plant_stale_ctx(snapshot):
    """Write a stale `ctx` into the session FILE, the way a PRE-FIX build left it.

    `save_session` now refuses a snapshot older than the transcript it rides with
    (arm 3, case F1) — so the leftover this pin starts from cannot be planted
    through the guarded door: it is written straight to disk, exactly as the old
    code would have left the file on disk.
    """
    p = os.path.join(stores.SESSIONS_DIR, SID + ".json")
    with open(p) as fh:
        doc = json.load(fh)
    doc["ctx"] = snapshot
    with open(p, "w") as fh:
        json.dump(doc, fh)

sess = architect.ensure_system_session()
check("setup: the architect session exists in the isolated store",
      sess.get("id") == SID, sess.get("id"))

# ---- the state the defect left behind: a transcript plus its turn-end snapshot ----
budget = httpapi.context_budget(httpapi.resolve_ctx_model(sess, None))
stale_tokens = int(budget * 0.9)          # the 111840-style "more than 100k" number
now = time.time()
sess["messages"] = [{"role": "user", "content": "recent", "ts": now},
                    {"role": "assistant", "content": "ok", "ts": now + 1}]
stores.save_session(sess)
plant_stale_ctx({"tokens_used": stale_tokens, "budget_tokens": budget,
                 "pct": round(stale_tokens / budget * 100, 1), "model": None,
                 "at": now - 9000.0})     # 2.5h older than the transcript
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

# ---- E: a PRE-clear in-memory snapshot must not resurrect the meter --------
# 2027-01-01, second arm (events.db): session.cleared fired at 21:02:04 and the
# session JSON carried the 18:34:08 snapshot again at 21:05. A turn snapshot read
# BEFORE the clear is saved by the aborted turn afterwards; `save_session`'s stale
# branch emptied messages/tool_cards/injects but wrote the old `ctx` back.
wiped = architect.ensure_system_session()
wiped["messages"] = [{"role": "user", "content": "pre-clear", "ts": now}]
stores.save_session(wiped)
plant_stale_ctx({"tokens_used": stale_tokens, "budget_tokens": budget,
                 "pct": round(stale_tokens / budget * 100, 1), "model": None,
                 "at": now - 9000.0})
pre_clear = stores.load_session(SID)          # the turn's in-memory snapshot
set_real_tokens(SID, prompt=stale_tokens, cached=0)

stores.clear_session(SID)                     # the operator's clear
set_real_tokens(SID, prompt=stale_tokens, cached=0)   # the aborted turn's own call
stores.save_session(pre_clear)                # ...and its end-of-turn save

back = stores.load_session(SID)
check("E1 a pre-clear snapshot cannot write ctx back over the clear",
      "ctx" not in back, "ctx=%r" % (back.get("ctx"),))
check("E2 the pre-clear snapshot cannot write the old transcript back either",
      back.get("messages") == [], back.get("messages"))
check("E3 the real-token register of that snapshot is dropped too",
      real_prompt_tokens(SID) is None, real_prompt_tokens(SID))
meter = httpapi.context_usage(SID)
check("E4 the cleared session's meter still measures the empty transcript",
      meter.get("tokens_used") != stale_tokens and meter.get("source") == "estimate",
      {k: meter.get(k) for k in ("tokens_used", "pct", "source")})
row2 = stores._session_summary_row(back) or {}
check("E5 the rail row of the cleared session keeps no stale saturation",
      row2.get("ctx_pct") is None and row2.get("ctx_tokens") is None,
      {k: row2.get(k) for k in ("ctx_pct", "ctx_tokens")})

# ---- F: a LIVE turn's in-memory snapshot must not outlive the transcript -----
# 2027-01-01, arm 3 (measured on the merged build): a turn RESUMED ACROSS a restart
# keeps its session dict in memory; popping `ctx` on disk did not stick, because the
# next save from that turn wrote the pre-wipe snapshot back (the exact 18:34 value,
# `at` unchanged, over a 21:03 transcript). A snapshot older than the newest message
# being saved is not a measurement of that transcript.
live = stores.load_session(SID)
live["messages"] = [{"role": "user", "content": "live", "ts": now}]
live["ctx"] = {"tokens_used": stale_tokens, "budget_tokens": budget,
               "pct": round(stale_tokens / budget * 100, 1), "model": None,
               "at": now - 9000.0}          # older than the transcript it rides with
stores.save_session(live)
back2 = stores.load_session(SID)
check("F1 a save refuses a ctx that predates the transcript it is saved with",
      "ctx" not in back2, "ctx=%r" % (back2.get("ctx"),))
fresh = stores.load_session(SID)
fresh["ctx"] = {"tokens_used": 1234, "budget_tokens": budget, "pct": 0.1,
               "model": None, "at": now + 1}     # == the newest message ts
stores.save_session(fresh)
back3 = stores.load_session(SID)
check("F2 a FRESH ctx is still persisted (at == newest message ts; not a blanket drop)",
      isinstance(back3.get("ctx"), dict)
      and back3["ctx"].get("tokens_used") == 1234, back3.get("ctx"))

# F3 — an EMPTY transcript cannot own a snapshot: that IS the reported shape
# ("more than 100k context" on an empty chat), so the guard must drop it there too.
empty = stores.load_session(SID)
empty["messages"] = []
empty["ctx"] = {"tokens_used": stale_tokens, "budget_tokens": budget, "pct": 90.0,
               "model": None, "at": now + 50}     # even a FUTURE-DATED one
stores.save_session(empty)
back4 = stores.load_session(SID)
check("F3 an empty transcript drops its ctx whatever its timestamp says",
      "ctx" not in back4, "ctx=%r" % (back4.get("ctx"),))

# F4 — a malformed message record must not abort the scan and keep a stale ctx.
odd = stores.load_session(SID)
odd["messages"] = ["not-a-dict", {"role": "user", "content": "hi", "ts": now + 1}]
odd["ctx"] = {"tokens_used": stale_tokens, "budget_tokens": budget, "pct": 90.0,
              "model": None, "at": now - 9000.0}
stores.save_session(odd)
back5 = stores.load_session(SID)
check("F4 a non-dict message does not abort the guard and keep the stale ctx",
      "ctx" not in back5, "ctx=%r" % (back5.get("ctx"),))

print("---")
print("92f443cda620: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
