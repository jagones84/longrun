#!/usr/bin/env python3
"""e3d9c6a401f8 — mid-turn auto-compaction fires when the inherited transcript is over the trigger

WHY (measured 2026-12-08, session `architect`): auto-compaction lived only at the
two HTTP turn entries (`httpapi.prepare_session_for_turn`, /api/chat + /api/chat
stream). A turn that STARTED below the trigger and inherited an oversized
transcript had NO compaction while it ran: `_trim_midturn` can only drop entries
the turn itself appended, so it returned 0 forever, the meter sat at 91% for a
whole 655 s / 7-round turn, and `context.auto_compact` fired only at 10:57:10
when an unrelated job notice started the next turn. Compaction depended on WHEN
a request landed, not on the threshold.

Locks down two behaviours:
  B1  `agent._midturn_compact` runs the REAL auto compaction when the turn is
      over the trigger — budget * AUTOCOMPACT_TARGET_PCT, origin="auto" — and
      swallows a compaction failure into {} instead of breaking the turn.
  B2  `httpapi.prepare_session_for_turn` no longer publishes a SUCCESS event for
      a compaction that compacted nothing (JAG-461 abort case): the skipped
      case gets its own kind, `context.auto_compact_skipped`, with the reason.

Run: python3 tests/acceptance/e3d9c6a401f8_mid_turn_auto_compaction_fires_when_the_inherited_transcript_is_over_the_trigger.py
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


from longrun.agent import agent as agent_mod          # noqa: E402
from longrun.core import httpapi                      # noqa: E402
from longrun.model import rllm                        # noqa: E402

calls = []


def fake_compact(session, budget_tokens=None, keep_recent=None, origin=None,
                 window_tokens=None):
    calls.append({"session": session, "budget": budget_tokens, "origin": origin})
    return {"session": session, "compacted": 407, "input_tokens": 120540,
            "tokens_after": 6354, "messages_before": 422, "messages_after": 16,
            "marker": "x"}


agent_mod._server = lambda: type("S", (), {"compact_session": staticmethod(
    fake_compact)})()

sess = {"id": "probe-midturn"}
stats = agent_mod._midturn_compact(sess, 200704)
check("B1 over-trigger turn compacts via the REAL auto entry (origin=auto)",
      calls and calls[0]["origin"] == "auto",
      calls)
check("B1 target is budget * AUTOCOMPACT_TARGET_PCT",
      calls and calls[0]["budget"] == int(200704 * rllm.AUTOCOMPACT_TARGET_PCT / 100.0),
      (calls, rllm.AUTOCOMPACT_TARGET_PCT))
check("B1 returns the compaction stats", stats.get("compacted") == 407, stats)

calls.clear()
agent_mod._server = lambda: type("S", (), {"compact_session": staticmethod(
    lambda *a, **k: (_ for _ in ()).throw(RuntimeError("router down")))})()
check("B1 a compaction failure is swallowed ({}), never breaks the turn",
      agent_mod._midturn_compact(sess, 200704) == {})

# B2: a no-op compaction must NOT be announced as a success.
published = []
httpapi.publish = lambda kind, **d: published.append((kind, d)) or {"id": 1}
httpapi.compact_session = lambda sid, target, origin=None, window_tokens=None: {
    "session": sid, "aborted": True, "compacted": 0, "input_tokens": 0,
    "tokens_after": 0, "marker": None}
httpapi.context_usage = lambda sid, model=None: {
    "available": True, "over_threshold": True, "pct": 74.4,
    "budget_tokens": 200704}
httpapi.load_session = lambda sid: {"id": sid, "messages": []}
httpapi.forget_real_tokens = lambda sid: None
getattr(httpapi, "rllm")
sess_out = httpapi.prepare_session_for_turn({"id": "probe-abort"}, model=None)
kinds = [k for k, _ in published]
check("B2 an aborted compaction is NOT published as a success",
      "context.auto_compact" not in kinds, kinds)
check("B2 the skip is published under its own kind with the reason",
      kinds.count("context.auto_compact_skipped") == 1
      and published[0][1].get("aborted") is True,
      published)
check("B2 the turn still returns the session",
      (sess_out or {}).get("id") == "probe-abort", sess_out)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
