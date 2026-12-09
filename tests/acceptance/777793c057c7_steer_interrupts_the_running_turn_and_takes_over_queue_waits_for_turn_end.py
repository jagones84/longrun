#!/usr/bin/env python3
"""777793c057c7 — steer interrupts and takes over, queue waits.

WHY (operator 2026-12-09): "steer should interrupt the working LLM and switch to
the new request, queue puts it in line". The old steer INJECTED the text into the
running turn (POST /api/chat/steer, no interruption). Now steer puts the message
at the FRONT of the queue and aborts the turn — the abort's `done` runs the same
flush every turn end runs, so the new request starts next with no race and
nothing lost. Queue (enqueueMsg push) still waits for the natural turn end.

Run: python3 tests/acceptance/777793c057c7_steer_interrupts_the_running_turn_and_takes_over_queue_waits_for_turn_end.py
"""
import io
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(rel):
    with io.open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


TR = _read("webui/assets/app/05-transcript.js")
SEND = _read("webui/assets/app/08-slash-send.js")
VOICE = _read("webui/assets/app/07-voice.js")
FEED = _read("webui/assets/app/15-feed.js")
BOOT = _read("webui/assets/app/23-layout-boot.js")
INDEX = _read("webui/index.html")

# 1. one interrupt door, owned by the queue module.
check("steerNow fronts the queue and aborts the turn",
      "function steerNow(m)" in TR
      and "q.unshift(it)" in TR
      and 'api("POST", "/api/chat/abort"' in TR)
check("steerNow is exported for the send path",
      "steerNow" in TR.split("// M3: module exports")[1]
      and "steerNow" in SEND)

# 2. the composer steer branch interrupts instead of injecting.
check("send() steer no longer injects into the running turn",
      "steerNow({ raw: _rawMsg" in SEND
      and "chat/steer" not in SEND)
check("queue still appends and waits",
      "enqueueMsg({ raw: _rawMsg" in SEND)

# 3. the queue chip steers the same way.
check("chip steers through the same door",
      "steerNow(it)" in TR
      and "chat/steer" not in TR)
check("chip says interrupt, not inject",
      "interrupt the running turn" in TR)

# 4. every surface promises interrupt, not inject.
check("mode button + menu promise interrupt",
      "interrupts it and goes next" in BOOT
      and "interrupt the running turn" in INDEX)
check("send-button tooltip promises interrupt for steer",
      "interrupt the running turn and send this prompt next" in FEED)

# 5. the live-voice talk-over stays inject-style, marked as deliberate.
check("voice talk-over is the one marked exception",
      "chat/steer" in VOICE
      and "Deliberate exception" in VOICE)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
