#!/usr/bin/env python3
"""0ea25e6e0566 — in-memory per-session runtime leaks (JAG-302).

The disk side of a session delete was already handled (JAG-179). These maps are
keyed by session id and had NO pruning, so they grew across every create / chat /
delete cycle:

  * `STEER_INBOX` — the OLD in-memory steer queue re-inserted an EMPTY list on
    every loop, leaving a permanent entry for every session that ever ran a turn
    (W0 replaced it with the typed durable `util.session_inbox`: drain leaves no
    pending entry, and delete removes the ledger);
  * `_REAL_PROMPT_TOKENS` / `_REAL_CACHED_TOKENS` — the measured ctx cache;
  * `_TURN_LOCKS` — one lock per session, never released;
  * `ABORT_INBOX` — a delete of an IDLE session left its abort flag forever.

Locked here: `drain_steer` pops its key; `forget_session_state` drops every
per-session entry on delete, while KEEPING the abort flag if a turn is still live.

Deterministic, no live model. Run: python3 tests/0ea25e6e0566_runtime_leak.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


from longrun.core import server as srv  # noqa: E402
from longrun.core import events  # noqa: E402
from longrun.util import steering as steer  # noqa: E402
from longrun.util import tracing as TR  # noqa: E402

SID = "v302leak"

# --- steer inbox does not accumulate entries (W0: the typed durable store) ---
steer.push_steer(SID, "hello")
check("steer queued", steer.has_steer(SID) is True)
check("drain returns the queued text", steer.drain_steer(SID) == ["hello"])
check("drain leaves NO pending entry behind", steer.pending_count(SID) == 0)
check("drain on an empty session returns []", steer.drain_steer(SID) == [])
check("drain on an empty session leaves no pending", steer.pending_count(SID) == 0)

# --- forget_session_runtime drops every per-session entry -------------------
steer.push_steer(SID, "x")
steer.ABORT_INBOX.add(SID)
TR.set_real_tokens(SID, prompt=111)
TR.set_real_tokens(SID, cached=22)
events._TURN_LOCKS[SID] = object()
srv.forget_session_state(SID)
check("steer entry cleared", steer.pending_count(SID) == 0 and steer.live_steers(SID) == [])
check("abort flag cleared when the session is idle", SID not in steer.ABORT_INBOX)
check("ctx cache cleared",
      TR.real_prompt_tokens(SID) is None and TR.real_cached_tokens(SID) == 0)
check("turn lock cleared", SID not in events._TURN_LOCKS)

# the active-chat registration is dropped too
SID3 = "v302leak3"
events._ACTIVE_CHAT[SID3] = {"ev0": 0, "ts": 0, "tok": object()}
srv.forget_session_state(SID3)
check("active-chat entry cleared", SID3 not in events._ACTIVE_CHAT)

# --- a LIVE turn must keep its abort flag -----------------------------------
SID2 = "v302leak2"
steer.push_abort(SID2)
events._ACTIVE_CHAT[SID2] = {"ev0": 0, "ts": 0, "tok": object()}
srv.forget_session_state(SID2)
check("abort flag kept while a turn is still live", steer.is_aborted(SID2) is True)
check("the live turn's active-chat entry is still dropped",
      SID2 not in events._ACTIVE_CHAT)
steer.clear_abort(SID2)

# ------------------------------------------------------------- source locks
s = read("src", "longrun", "core/server.py") + read("src", "longrun", "core/httpapi.py")
st = read("src", "longrun", "util/steering.py")
check("steering delegates to the typed SessionInbox (no in-memory queue map)",
      "from longrun.util import session_inbox" in st)
check("delete path forgets the session runtime", "forget_session_state(sid)" in s)
check("runtime cleanup delegates the ctx cache to the tracing owner",
      "forget_real_tokens(sid)" in read("src", "longrun", "memory/stores.py"))
check("the runtime cleanup delegates to the registry owner",
      "forget_session_runtime(sid)" in read("src", "longrun", "memory/stores.py"))
check("the registry owner pops the turn lock under its own guard",
      "_TURN_LOCKS.pop(sid, None)" in read("src", "longrun", "core/events.py"))

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)

