#!/usr/bin/env python3
"""a3a404f97cc7 — inflight resume failure persists an error reply and a terminal reason

WHY (operator, item 7 — "be diagnosed with foolish accuracy and fixed forever"):
a pinned session ("Telegram") STOPPED with no reason after a resume. In
`core.inflight._continue_turnstate` the `except Exception` around `chat_once`
dropped the durable checkpoint but persisted NO error reply and published NO
terminal error; the `finally` then ran `turn_end(...)` which published
`chat.done`, so the UI closed the turn as if it had finished — the silent death.

This pin drives the REAL `_continue_turnstate` through its injectable seams
(the module imports `events`/`stores`/`agent`/`turnstate` by name, so patching
those module attributes is enough — no server, no model, no network) and asserts
a FAILED resume leaves the SAME trace the chat worker does: an explicit
`⚠️ error: <reason>` reply on the pre-turn mark, and a `chat.error` terminal
event. It must FAIL on the pre-fix code (no reply persisted, no chat.error).

Run: python3 tests/acceptance/a3a404f97cc7_inflight_resume_failure_persists_an_error_reply_and_a_terminal_reason.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import inflight  # noqa: E402
from longrun.core import events  # noqa: E402
from longrun.core import turnstate  # noqa: E402
from longrun.memory import stores  # noqa: E402
from longrun.agent import agent  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _drive(chat_raises):
    """Run `_continue_turnstate` once with patched seams; return what it did."""
    tmp = tempfile.mkdtemp(prefix="inflight-fail-")
    turnstate._DIR = os.path.join(tmp, "turnstate")
    inflight.INFLIGHT = os.path.join(tmp, "inflight_turns.json")
    os.makedirs(turnstate._DIR, exist_ok=True)
    sid = "resume-t"
    # A durable parked checkpoint exists when boot resumes the session.
    turnstate.begin(sid, iters=0, work_steps=0)
    turnstate.park(sid)
    sess = {"id": sid, "model": "test-model",
            "messages": [{"role": "user", "content": "finish the job"}]}

    published = []
    persisted = []

    orig = (events.publish, stores.load_session, agent.chat_once,
            stores.ensure_reply_persisted)
    events.publish = lambda kind, **d: published.append((kind, d))
    stores.load_session = lambda s: sess
    if chat_raises:
        def _boom(*_a, **_k):
            raise RuntimeError("provider exploded")
        agent.chat_once = _boom
    else:
        agent.chat_once = lambda *_a, **_k: {"content": "done"}

    def _ensure(_sess, since, error=None, model=None):
        persisted.append({"since": since, "error": error, "model": model})
        row = {"role": "assistant", "content": stores.ERROR_PREFIX + str(error)}
        _sess.setdefault("messages", []).append(row)
        return row

    stores.ensure_reply_persisted = _ensure
    try:
        inflight._continue_turnstate(sid, {"state": "parked", "iters": 0})
    finally:
        (events.publish, stores.load_session, agent.chat_once,
         stores.ensure_reply_persisted) = orig
    return {"sid": sid, "sess": sess, "published": published,
            "persisted": persisted, "checkpoint": turnstate.load(sid)}


r = _drive(chat_raises=True)

# A1 — the error reply is persisted on the pre-turn mark (len of messages before
# the resumed turn ran = 1: the single user message).
check("A1 error reply persisted on the pre-turn mark",
      len(r["persisted"]) == 1
      and r["persisted"][0]["error"] == "provider exploded"
      and r["persisted"][0]["since"] == 1,
      r["persisted"])

# A2 — the transcript therefore shows the reason to the operator.
check("A2 transcript carries the visible error row",
      any(m.get("role") == "assistant" and "error:" in str(m.get("content"))
          for m in r["sess"]["messages"]),
      r["sess"]["messages"])

# A3 — a terminal `chat.error` names the reason (what the UI/Telegram close on).
check("A3 a terminal chat.error is published with the reason",
      any(k == "chat.error" and d.get("error") == "provider exploded"
          for k, d in r["published"]),
      r["published"])

# A4 — the errored turn is not resurrected: its checkpoint is dropped.
check("A4 the failed turn's checkpoint is dropped",
      r["checkpoint"] is None, r["checkpoint"])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
