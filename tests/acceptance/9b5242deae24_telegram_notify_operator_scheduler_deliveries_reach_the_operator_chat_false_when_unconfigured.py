#!/usr/bin/env python3
"""9b5242deae24 — gap P3 wiring: scheduler deliveries can reach Telegram.

The scheduler shipped with three delivery classes but its default sender
recorded `logged`: core/telegram exposed no public operator send. Now
channel.notify_operator is that surface and scheduler._default_sender
uses it.

  T1 with a fake live client + a paired active chat, notify_operator
     sends to that chat and returns True
  T2 with no token, notify_operator returns False (never raises)
  T3 with a token but nobody paired, returns False
  T4 scheduler._default_sender delegates: True with the fake client,
     and _deliver records the requested class (not `logged`)

Deterministic: module attributes stubbed, no network, no real send.
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import scheduler  # noqa: E402
from longrun.core.telegram import channel  # noqa: E402

CHECKS = []


def check(name, ok, detail=""):
    CHECKS.append(bool(ok))
    print("%s %s %s" % ("PASS" if ok else "FAIL", name, detail))


class FakeClient:
    def __init__(self):
        self.sent = []

    def send_message(self, chat_id, text, **kw):
        self.sent.append((chat_id, text))
        return {"message_id": 1}


fake = FakeClient()
orig_client, orig_token = channel._client, channel._token
orig_load = channel.binding.load
try:
    channel._client = fake
    channel._token = lambda: "fake-token"
    channel.binding.load = lambda: {"active_chat": 4242, "paired": [{"chat_id": 4242}]}
    check("T1", channel.notify_operator("scheduler says hi")
          and fake.sent == [(4242, "scheduler says hi")], str(fake.sent))

    channel._token = lambda: ""
    check("T2", channel.notify_operator("x") is False, "no token -> False")

    channel._token = lambda: "fake-token"
    channel.binding.load = lambda: {"active_chat": None, "paired": []}
    check("T3", channel.notify_operator("x") is False, "nobody paired -> False")

    channel.binding.load = orig_load
    channel.binding.load = lambda: {"active_chat": 4242, "paired": [{"chat_id": 4242}]}
    eff, note = scheduler._deliver("telegram_summary", "expiry soon", None)
    check("T4", eff == "telegram_summary" and fake.sent[-1][1] == "expiry soon",
          "scheduler delivered via notify_operator: %s %s" % (eff, note))
finally:
    channel._client, channel._token = orig_client, orig_token
    channel.binding.load = orig_load

print("telegram notify pin: %d/%d" % (sum(CHECKS), len(CHECKS)))
sys.exit(0 if all(CHECKS) else 1)
