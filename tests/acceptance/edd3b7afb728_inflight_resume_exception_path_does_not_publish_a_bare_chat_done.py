#!/usr/bin/env python3
"""edd3b7afb728 — inflight resume exception path does not publish a bare chat.done

WHY (operator, item 7): the silent death of a resumed turn. `_continue_turnstate`
swallowed the exception from `chat_once` and its `finally` called
`turn_end(sid, tok)` with the DEFAULT `publish_done=True`, so a failed resume
emitted `chat.done` — the terminal frame that tells every UI the turn FINISHED.
The fix passes `publish_done=False` on a failed turn, so `chat.error` is the only
terminal frame (telegram/channel.py: "a FAILED turn publishes `chat.error`,
never `chat.done`").

Drives the REAL `_continue_turnstate` (injectable seams monkeypatched, no server,
model or network): a failed resume must NOT publish `chat.done` and MUST publish
`chat.error`; a successful resume is the control — it still closes with
`chat.done` and no `chat.error`. It must FAIL on the pre-fix code (a bare
`chat.done` is emitted for the failure).

Run: python3 tests/acceptance/edd3b7afb728_inflight_resume_exception_path_does_not_publish_a_bare_chat_done.py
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
    """Run `_continue_turnstate` once with patched seams; return the event kinds."""
    tmp = tempfile.mkdtemp(prefix="inflight-term-")
    turnstate._DIR = os.path.join(tmp, "turnstate")
    inflight.INFLIGHT = os.path.join(tmp, "inflight_turns.json")
    os.makedirs(turnstate._DIR, exist_ok=True)
    sid = "resume-t"
    turnstate.begin(sid, iters=0, work_steps=0)
    turnstate.park(sid)
    sess = {"id": sid, "model": "test-model",
            "messages": [{"role": "user", "content": "finish the job"}]}

    published = []
    orig = (events.publish, stores.load_session, agent.chat_once,
            stores.ensure_reply_persisted)
    events.publish = lambda kind, **d: published.append((kind, d))
    stores.load_session = lambda s: sess
    stores.ensure_reply_persisted = lambda *_a, **_k: None
    if chat_raises:
        def _boom(*_a, **_k):
            raise RuntimeError("provider exploded")
        agent.chat_once = _boom
    else:
        agent.chat_once = lambda *_a, **_k: {"content": "done"}
    try:
        inflight._continue_turnstate(sid, {"state": "parked", "iters": 0})
    finally:
        (events.publish, stores.load_session, agent.chat_once,
         stores.ensure_reply_persisted) = orig
    return [k for k, _ in published], published


fails, fp = _drive(chat_raises=True)

# B1 — the whole point: no `chat.done` for a turn that actually FAILED.
check("B1 a failed resume publishes NO chat.done",
      "chat.done" not in fails, fails)

# B2 — ...the terminal frame it DOES publish is `chat.error`.
check("B2 a failed resume publishes chat.error as the terminal frame",
      "chat.error" in fails, fails)

# B3 — control: a SUCCESSFUL resume still closes with `chat.done` (and never a
# spurious error), so the fix narrowed the event, not removed it.
oks, _op = _drive(chat_raises=False)
check("B3 a successful resume still publishes chat.done",
      "chat.done" in oks and "chat.error" not in oks, oks)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
