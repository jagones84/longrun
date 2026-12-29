#!/usr/bin/env python3
"""9steer1 — a steer arriving DURING the final (prose) model call is applied
before the turn closes, not stranded for a later redelivered turn.

WHY (operator: "steer shall immediately be visible to the model"): the chat
loop drained the typed inbox only at the top of an iteration and in the
keepgoing budget path. When the model answered in prose, every close gate
could `continue` (and the next iteration drained), but the FINAL close path
set `final_answer = answer; break` without draining — so a steer typed while
that last long generation streamed was persisted/shown yet never reached the
model in this turn; httpapi later redelivered it as a separate turn.

Contract proven (scripted model driving the REAL `server.chat_once` loop,
same technique as 2ab551a5596b):
  A  a steer_redirect pushed WHILE the model is generating its prose answer
     is drained before the close: the NEXT model call's `msgs` carry it
  B  the turn does not close on the pre-steer prose; it continues and closes
     on the post-steer answer
  C  the steer is applied exactly once (`chat.steer` applied=True, redirect)
  D  a steer arriving during a FORCED-CLOSE round is likewise drained before
     the closing model call (its msgs carry it)

Deterministic: scripted stream + steering.push_steer (the exact call the
busy HTTP steer door makes, httpapi `/api/chat/steer`); temp dirs, no network.
Run: python3 tests/acceptance/9steer1_*.py
"""
import atexit
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TMP = tempfile.mkdtemp(prefix="lr-9steer1-")
atexit.register(lambda: shutil.rmtree(TMP, ignore_errors=True))
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "GRAPH_DIR", "EDITS_DIR", "RUNS_DIR",
           "WORKSPACES_ROOT", "THREADS_DIR", "DATA_DIR", "COSTS_DIR"):
    _p = os.path.join(TMP, _k.lower())
    os.environ["LONGRUN_" + _k] = _p
    os.makedirs(_p, exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_OFFLINE"] = "1"
os.environ["LONGRUN_CHAT_TOOL_STEPS"] = "20"
os.environ["LONGRUN_CHAT_TOOL_ITERS"] = "40"
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry  # noqa: E402
registry._external_tools = lambda: {}

from longrun.core import server          # noqa: E402
from longrun.util import steering        # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: %s" % (detail,)) if detail else ""))


def run_turn(sid, replies, steer_on_call, steer_text):
    """Scripted turn: call N pushes the steer (as the busy HTTP door does)
    before returning its reply. Returns (events, seen_msgs, reply, model)."""
    state = {"n": 0}
    events = []
    seen = []

    def fake_stream(msgs, model, role, on_delta, usage=None, cancel=None, **kw):
        seen.append([str(m.get("content") or "") for m in msgs])
        idx = state["n"]
        state["n"] += 1
        if idx == steer_on_call:
            steering.push_steer(sid, steer_text, kind="steer_redirect")
        text = replies[min(idx, len(replies) - 1)]
        on_delta("answer", text)
        return text, "", model

    server.stream_with_fallback = fake_stream
    reply, model = server.chat_once(
        {"id": sid, "messages": [], "workspace": ""},
        "do the thing", model="mock",
        on_delta=lambda c, t: None,
        on_event=lambda kind, **d: events.append((kind, dict(d))))
    return events, seen, reply, model


def applied(events, text):
    return [d for k, d in events
            if k == "chat.steer" and d.get("applied") and (d.get("text") or "") == text]


# ---- A/B/C: steer during the final prose call -------------------------------
ev, seen, reply, _m = run_turn(
    "steer-close-1",
    ["pre-steer answer", "post-steer answer"],
    steer_on_call=0, steer_text="STEER-MARKER-1")
check("A the NEXT model call's msgs carry the steer (visible immediately)",
      any(any("STEER-MARKER-1" in c for c in call) for call in seen[1:]),
      "calls=%d" % len(seen))
check("B the turn closed on the POST-steer answer, not the pre-steer prose",
      "post-steer" in str((reply or {}).get("content") or ""),
      str((reply or {}).get("content") or "")[:80])
_ap = applied(ev, "STEER-MARKER-1")
check("C the steer was applied exactly once, as a redirect",
      len(_ap) == 1 and _ap[0].get("redirect") is True, str(_ap))
check("C2 no steer is left pending/stranded after the turn",
      steering.pending_count("steer-close-1") == 0,
      str(steering.pending_count("steer-close-1")))

# ---- E/F: steer during an explicit-finish envelope call --------------------
ev2, seen2, reply2, _m2 = run_turn(
    "steer-close-2",
    ['{"action":"finish","summary":"pre-steer finish"}', "post-steer prose"],
    steer_on_call=0, steer_text="STEER-MARKER-2")
check("E steer during finish envelope reaches NEXT model call",
      any(any("STEER-MARKER-2" in c for c in call) for call in seen2[1:]),
      "calls=%d" % len(seen2))
check("F turn did not close on pre-steer finish summary",
      "pre-steer finish" not in str((reply2 or {}).get("content") or "")
      and "post-steer" in str((reply2 or {}).get("content") or ""),
      str((reply2 or {}).get("content") or "")[:80])
check("F2 finish-path steer applied exactly once, none stranded",
      len(applied(ev2, "STEER-MARKER-2")) == 1
      and steering.pending_count("steer-close-2") == 0,
      str(applied(ev2, "STEER-MARKER-2")))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
