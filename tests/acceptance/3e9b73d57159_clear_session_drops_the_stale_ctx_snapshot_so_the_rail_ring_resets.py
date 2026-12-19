#!/usr/bin/env python3
"""3e9b73d57159 — clear_session drops the stale ctx snapshot so the rail ring resets

WHY: 2026-12-19 (operator): after `sessions.reset` the sessions rail kept the last
turn's context ring (Janitor 24%, ASKME 40%, Maintainer Lead 46%) for transcripts
that no longer exist, until the operator opened each chat. The reset wiped messages,
tool_cards and injects but left `sess["ctx"]` — the turn-end router snapshot — in the
document, and the rail row builder serves that stale `ctx_pct` forever.

PIN: `_clear_now` must pop `sess["ctx"]` with the transcript, so the row honestly
carries None (the rail's hidden placeholder) until the backfill re-measures.

Run: python3 tests/acceptance/3e9b73d57159_clear_session_drops_the_stale_ctx_snapshot_so_the_rail_ring_resets.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.memory import stores

# A session document with a stale turn-end ctx snapshot.
sess = {"id": "pin-stale-ctx", "messages": [{"role": "user", "text": "hi", "ts": 1}],
        "tool_cards": [], "injects": [], "ctx": {"pct": 40.0, "tokens_used": 1000,
                                                 "budget_tokens": 2500, "at": 1.0}}
stores.save_session(sess)
check("setup: session saved with ctx snapshot", stores.load_session("pin-stale-ctx") is not None)

# The wipe must drop the snapshot WITH the transcript.
got = stores.clear_session("pin-stale-ctx")
check("clear_session returns the session", got is not None)
check("messages wiped", got.get("messages") == [])
check("stale ctx snapshot dropped", "ctx" not in got, "ctx=%r" % (got.get("ctx"),))

# And the persisted document must not keep it either.
doc = stores.load_session("pin-stale-ctx")
check("persisted document has no ctx", doc is not None and "ctx" not in doc)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
