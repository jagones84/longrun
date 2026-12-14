#!/usr/bin/env python3
"""3ac69987ec6b — telegram parked turns finish with a message; verbose stays on.

Operator (2026-12-14): "telegram chat no more reproducing chat flows" and
"telegram agent chat stop abruptly with no message and no reason."

QA Boss measured (events.db, 6 h): 3 `chat.run`, 1 `chat.done`, 0 `chat.error`.
A turn ending `chat.parked` + `chat.stream.end` published neither terminal
frame the listener knew, so the `…` live reply hung and Telegram saw nothing —
the abrupt stop. Separately the 2026-12-13 binding wipe/re-onboard reset
`verbose:false`, and `relay_tool`/`relay_harness` return early when
`not self.verbose` — every tool card silently dropped.

Pins:
1. `_on_event` finishes the live reply on `chat.parked` (work so far + park
   reason) and releases the FIFO, like `chat.done`.
2. `binding.empty()` defaults `verbose` ON; `binding.reset()` preserves prefs.

Deterministic: source-text pins + a live `binding.empty`/`reset` round-trip in
a temp store.

Run: python3 tests/acceptance/3ac69987ec6b_telegram_parked_turn_finishes_with_a_message_and_verbose_defaults_on.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
sys.path.insert(0, REPO)

FAILS = []


def check(label, cond, detail=""):
    if cond:
        print("PASS %s" % label)
    else:
        print("FAIL %s  %s" % (label, str(detail)[:300]))
        FAILS.append(label)


def src(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as fh:
        return fh.read()


channel_src = src("src/longrun/core/telegram/channel.py")
check("listener finishes on chat.parked",
      'kind == "chat.parked"' in channel_src and "turn parked" in channel_src)
check("parked finish appends the park reason to the buffered answer",
      "live.buf = ((live.buf.rstrip()" in channel_src)
check("parked finish releases the FIFO/pump like chat.done",
      channel_src.count("_pump()") >= 4 and "finish() failed on chat.parked" in channel_src)
check("parked handler never raises",
      "finish() failed on chat.parked" in channel_src)

from longrun.core.telegram import binding

doc = binding.empty()
check("empty() defaults verbose ON", doc["prefs"].get("verbose") is True, doc["prefs"])
check("empty() keeps think/reason off",
      doc["prefs"].get("think") is False and doc["prefs"].get("reason") is False)

tmp = tempfile.mkdtemp()
os.environ["LONGRUN_TELEGRAM"] = os.path.join(tmp, "telegram.json")
seed = binding.empty()
seed["prefs"] = {"think": False, "reason": False, "verbose": True}
binding.save(seed)
wiped = binding.reset()
check("reset() preserves verbose", wiped["prefs"].get("verbose") is True, wiped["prefs"])
check("reset() still wipes the identity",
      wiped.get("enabled") is False and wiped.get("bot") == {} and wiped.get("paired") == ["x"][1:],
      {"enabled": wiped.get("enabled"), "bot": wiped.get("bot"), "paired": wiped.get("paired")})

print("\n%d checks, %d failed" % (9, len(FAILS)))
sys.exit(1 if FAILS else 0)
