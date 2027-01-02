#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the telegram relay never blocks the publish thread.) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""2dc69144568a — the telegram relay never blocks the publish thread.

WHY (diagnosis, 2026-12-15): `core/events.py` calls listeners inline on the
publisher thread, and the Telegram listener did its Bot API I/O synchronously
(`_Live` sends/edits via urllib, a fresh TLS handshake per call). Every publish
on the bound session therefore paid full Telegram latency — HANDOFF measures
~66s/turn, ~91% of it TLS round-trips — wedging the turn that published.
`stop()` additionally joined the poll thread for poll_timeout+5 (35s), feeding
the "harness restart blocks everything" report.

Pins:
1. A publish on a slow Bot API returns immediately (the listener is
   enqueue-only); the worker delivers the messages off the publish thread.
2. Card/text order is unchanged (placeholder first, final last, FIFO drain).
3. The relay queue is bounded: flooding events past the cap never blocks the
   publisher and the queue never exceeds the cap.
4. `stop()` joins with a 5s budget (matches `shutdown.run_all`), not
   poll_timeout+5.

Deterministic: a fake slow/blocking Bot client, no network, no model.

Run: python3 tests/acceptance/2dc69144568a_telegram_relay_never_blocks_the_publish_thread_and_preserves_order.py
"""
import os
import sys
import tempfile
import threading
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
sys.path.insert(0, REPO)

_tmp = tempfile.mkdtemp(prefix="tg-relay-")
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

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


from longrun.core import events as _events  # noqa: E402
from longrun.core.telegram import binding, channel  # noqa: E402

doc = binding.empty()
doc["enabled"] = True
doc["paired"] = [{"chat_id": 9, "user_id": 1, "username": "u", "title": "owner"}]
doc["active_chat"] = 9
binding.save(doc)


class SlowClient:
    """Each send costs `delay` seconds (the TLS round-trip, scaled down)."""

    def __init__(self, delay=0.3, gate=None):
        self.calls = []
        self.delay = delay
        self.gate = gate
        self.mid = 100

    def _wait(self):
        if self.gate is not None:
            self.gate.wait(timeout=20)
        elif self.delay:
            time.sleep(self.delay)

    def send_message(self, chat_id, text, **kw):
        self._wait()
        self.mid += 1
        self.calls.append(("sendMessage", str(text)))
        return {"message_id": self.mid}

    def edit_message_text(self, chat_id, message_id, text, **kw):
        self._wait()
        self.calls.append(("editMessageText", str(text)))
        return {"ok": True}

    def delete_message(self, chat_id, message_id):
        self.calls.append(("deleteMessage", str(message_id)))
        return {"ok": True}

    def send_chat_action(self, chat_id, action="typing"):
        self.calls.append(("sendChatAction", action))
        return {"ok": True}


# ---- Phase 1: publish is enqueue-only ----------------------------------------
channel._client = SlowClient(delay=0.3)
channel._live["obj"] = None
channel._attach_listener()
try:
    t0 = time.monotonic()
    _events.publish("chat.delta", session="telegram", channel="answer",
                    text="hello ")
    _events.publish("chat.delta", session="telegram", channel="answer",
                    text="world")
    _events.publish("chat.done", session="telegram")
    elapsed = time.monotonic() - t0
    check("P1 publish returns immediately while the Bot API is slow",
          elapsed < 0.15, "%.3fs" % elapsed)
    check("P2 the relay drains off the publish thread",
          hasattr(channel, "_relay_flush") and channel._relay_flush(timeout=60),
          "no drain seam or it timed out")
    texts = [t for _m, t in channel._client.calls if _m != "sendChatAction"]
    joined = "\n".join(texts)
    check("P3 the answer text is delivered in order (hello before world)",
          "hello" in joined and "world" in joined
          and joined.index("hello") < joined.index("world"), joined[-200:])
    kinds = [m for m, _t in channel._client.calls if m != "sendChatAction"]
    check("P4 the placeholder is sent before the final render",
          kinds and kinds[0] == "sendMessage", kinds)
finally:
    channel._detach_listener()

# ---- Phase 2: the queue is bounded while the worker is wedged --------------
gate = threading.Event()
channel._client = SlowClient(gate=gate)
channel._live["obj"] = None
channel._pending.clear()
channel._attach_listener()
try:
    channel._on_event({"kind": "chat.delta", "session": "telegram",
                       "channel": "answer", "text": "x"})
    time.sleep(0.2)  # let the worker wedge inside the first slow send
    cap = getattr(channel, "_RELAY_MAX", 512)
    t0 = time.monotonic()
    for _ in range(cap + 100):
        channel._on_event({"kind": "chat.run", "session": "telegram",
                           "run_id": "r"})
    flood = time.monotonic() - t0
    check("P5 flooding past the cap never blocks the publisher",
          flood < 2.0, "%.2fs for %d events" % (flood, cap + 100))
    queued = len(getattr(channel, "_relay_items", []))
    check("P6 the relay queue stays bounded under a flood",
          queued <= cap, "queued=%d cap=%d" % (queued, cap))
finally:
    gate.set()
    channel._relay_flush(timeout=60)
    channel._detach_listener()
    channel._live["obj"] = None
    channel._pending.clear()

# ---- Phase 3: stop() joins with a 5s budget ----------------------------------
src = open(os.path.join(REPO, "src", "longrun", "core", "telegram",
                        "channel.py"), encoding="utf-8").read()
stop_src = src[src.index("def stop():"):]
stop_src = stop_src[:stop_src.index("\ndef reconnect():")]
check("P7 stop() caps the poll join at 5s (shutdown.run_all budget)",
      "5.0" in stop_src and "join(timeout" in stop_src
      and "_poll_timeout()" not in stop_src,
      stop_src[:300])
check("P8 the relay worker is joined with a bounded budget too",
      stop_src.count("join(timeout") >= 2 and "_poll_timeout() + 5" not in stop_src,
      stop_src[:300])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
