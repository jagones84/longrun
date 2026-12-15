#!/usr/bin/env python3
"""6b08abe2b389 — a failed turn releases the Telegram live reply and queued messages start

WHY (measured 2026-12-09, session `telegram`): every model failure published
`chat.error` and NO `chat.done` (the detached worker runs
`turn_end(publish_done=False)`). `_Live.finish()` was called only on `chat.done`,
so `_live["obj"]` stayed set forever: the typing heartbeat kept pulsing and
`_pump` never started a later message ("I send from Telegram and nothing happens,
no error; the desktop WebUI is fine").

Run: python3 tests/acceptance/6b08abe2b389_a_failed_turn_releases_the_telegram_live_reply_and_queued_messages_start.py
"""
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
_tmp = tempfile.mkdtemp(prefix="tg-wedge-")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


os.environ["LONGRUN_OFFLINE"] = "1"
os.environ["LONGRUN_OPTIMIZER"] = "0"
for _key in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "GRAPH_DIR", "EDITS_DIR",
             "RUNS_DIR", "ROLES_DIR", "COSTS_DIR", "THREADS_DIR"):
    _p = os.path.join(_tmp, _key.lower())
    os.makedirs(_p, exist_ok=True)
    os.environ["LONGRUN_" + _key] = _p
os.environ["LONGRUN_DB"] = os.path.join(_tmp, "events.db")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(_tmp, "agents.json")
os.environ["LONGRUN_TELEGRAM"] = os.path.join(_tmp, "telegram.json")

from longrun.core.telegram import channel  # noqa: E402
from longrun.core import httpapi as _httpapi  # noqa: E402


class FakeClient:
    def __init__(self):
        self.calls = []

    def send_message(self, chat_id, text, **kw):
        self.calls.append(("sendMessage", text))
        return {"message_id": len(self.calls) + 100}

    def edit_message_text(self, chat_id, message_id, text, **kw):
        self.calls.append(("editMessageText", text))
        return {"ok": True}

    def delete_message(self, chat_id, message_id):
        self.calls.append(("deleteMessage", message_id))
        return {"ok": True}

    def send_chat_action(self, chat_id, action="typing"):
        self.calls.append(("sendChatAction", action))
        return {"ok": True}


class FakeLive:
    """The one fact that matters here: finish marks the reply done and clears it."""

    INSTANCES = []

    def __init__(self, chat_id):
        self.chat_id = chat_id
        self.done = False
        self.finishes = []
        FakeLive.INSTANCES.append(self)

    def finish(self, override=None):
        if self.done:
            return
        self.finishes.append(override)
        self.done = True
        if channel._live.get("obj") is self:
            channel._live["obj"] = None


channel._client = FakeClient()
channel._pending.clear()
channel._live["obj"] = None
_OrigLive = channel._Live
channel._Live = FakeLive

try:
    # A: the terminal frame of a FAILED turn releases the live reply.
    live = FakeLive(9)
    channel._live["obj"] = live
    channel._attach_listener()   # the relay worker must run to drain _on_event
    channel._on_event({"kind": "chat.error", "session": channel.binding.SESSION_ID,
                       "error": "The provider refused this request"})
    channel._relay_flush(timeout=30)
    check("A1 chat.error finishes the live reply",
          live.finishes and "provider refused" in str(live.finishes[-1]), live.finishes)
    check("A2 chat.error clears _live, so the typing heartbeat stops",
          channel._live.get("obj") is None)

    # B: on_finish('failed') is the second guarantee (a lost error event still releases).
    started = []

    def _start_failed(sid, message, mode="", **kw):
        started.append((sid, message, mode))
        kw["on_finish"]("failed")
        return {"ok": True, "session": sid, "turn_id": "t1", "goal_mode": False}

    _orig_start = _httpapi.start_session_turn
    _httpapi.start_session_turn = _start_failed
    try:
        channel._start_turn(9, "hello", "", 1)
    finally:
        _httpapi.start_session_turn = _orig_start
    live2 = FakeLive.INSTANCES[-1]
    check("B1 a failed worker exit finishes the reply",
          live2.finishes and "failed" in str(live2.finishes[-1]), live2.finishes)
    check("B2 a failed worker exit clears _live", channel._live.get("obj") is None)
    check("B3 the message reached the shared starter", started and started[0][0] == "telegram",
          started)

    # C: with the reply released, the FIFO actually starts the next message.
    ran = []
    channel._pending.clear()
    channel._live["obj"] = None
    _orig_turn = channel._start_turn
    channel._start_turn = lambda cid, msg, mode, mid: ran.append((cid, msg))
    try:
        channel._enqueue(9, "next", "", 2)
    finally:
        channel._start_turn = _orig_turn
    check("C1 a queued message starts once no live reply holds the FIFO",
          ran == [(9, "next")], ran)

    # D: a message typed behind a live turn says so instead of vanishing silently.
    channel._pending.clear()
    channel._client = FakeClient()
    channel._live["obj"] = FakeLive(9)
    _orig_turn = channel._start_turn
    channel._start_turn = lambda *a: None
    try:
        channel._enqueue(9, "queued", "", 3)
    finally:
        channel._start_turn = _orig_turn
    _texts = [t for _m, t in channel._client.calls]
    check("D1 a queued message is announced, never silent",
          any("queued behind" in str(t) for t in _texts), _texts)
    channel._live["obj"] = None
    channel._pending.clear()
finally:
    channel._Live = _OrigLive

shutil.rmtree(_tmp, ignore_errors=True)
print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
