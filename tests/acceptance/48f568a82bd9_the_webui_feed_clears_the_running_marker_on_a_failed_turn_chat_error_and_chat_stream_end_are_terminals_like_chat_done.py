#!/usr/bin/env python3
"""48f568a82bd9 — the WebUI feed clears the running marker on EVERY terminal frame.

WHY (operator report 2026-12-13, session `architect`):

  "at the end of goal the chat session never unlock remain in that run status
   (doing nothing forever)"

Measured in the durable log: a GOAL auto-continue turn (#6029815) ran
19:39:03 -> 19:56:00 and ended with `chat.error` (#6059741) + `chat.stream.end`
(#6059746) and NO `chat.done`. Every streaming worker ends a turn with
`turn_end(publish_done=False)` + `chat.stream.end`, and the agent's `chat.done`
(agent.py) is reached ONLY on the success path — so a turn that FAILED (a provider
error, an empty reply) publishes no `chat.done`.

The Telegram channel already treats `chat.error` as the terminal for such a turn
(telegram/channel.py: "a FAILED turn publishes `chat.error`, never `chat.done` …
the live reply … stayed alive forever"). The WebUI's global FEED
(15-feed.js `connectFeed`) listened for `chat.done` ONLY, so the rail chip and the
composer (Stop mode) stayed marked RUNNING with nothing running — the exact
"never unlock … doing nothing forever".

Run: python3 tests/acceptance/48f568a82bd9_the_webui_feed_clears_the_running_marker_on_a_failed_turn_chat_error_and_chat_stream_end_are_terminals_like_chat_done.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


JS = os.path.join(REPO, "webui", "assets", "app", "15-feed.js")
PY = os.path.join(REPO, "src", "longrun", "core", "httpapi.py")
AG = os.path.join(REPO, "src", "longrun", "agent", "agent.py")
TG = os.path.join(REPO, "src", "longrun", "core", "telegram", "channel.py")

check("A0 the feed renderer exists", os.path.exists(JS), JS)
check("A1 the streaming worker exists", os.path.exists(PY), PY)

js = open(JS, encoding="utf-8").read() if os.path.exists(JS) else ""
py = open(PY, encoding="utf-8").read() if os.path.exists(PY) else ""
ag = open(AG, encoding="utf-8").read() if os.path.exists(AG) else ""
tg = open(TG, encoding="utf-8").read() if os.path.exists(TG) else ""

# ------------------------------------------------ the server publishes the frames
check("B1 the streaming worker ends the turn with publish_done=False",
      'turn_end(sess["id"], _turn_tok, publish_done=False)' in py)
check("B2 the worker publishes chat.stream.end UNCONDITIONALLY (a terminal)",
      'publish("chat.stream.end", session=sess["id"]' in py)
# the SUCCESS-only terminal — the reason a FAILED turn has no chat.done
check("B3 the agent's chat.done rides the SUCCESS path only",
      'publish("chat.done", session=sess["id"], message_id=' in ag)
# the precedent the feed must match
check("B4 Telegram already finishes a turn on chat.error",
      'kind == "chat.error"' in tg)

# ------------------------------------------------ the feed must clear on EVERY terminal
check("C1 the feed still listens for chat.done",
      'addEventListener("chat.done"' in js)
check("C2 the feed listens for chat.error", 'addEventListener("chat.error"' in js)
check("C3 the feed listens for chat.stream.end",
      'addEventListener("chat.stream.end"' in js)

_he = re.search(r'addEventListener\("chat\.error",\s*([A-Za-z_$][\w$]*)\)', js)
_hs = re.search(r'addEventListener\("chat\.stream\.end",\s*([A-Za-z_$][\w$]*)\)', js)
check("D1 chat.error is bound to a NAMED handler", bool(_he),
      _he.group(0) if _he else "no named handler")
check("D2 chat.stream.end reuses the SAME handler (one terminal path)",
      bool(_he and _hs and _he.group(1) == _hs.group(1)))

_name = _he.group(1) if _he else ""
_hd = (re.search(r'const %s\s*=\s*[^;{]*=>\s*\{(.*?)\n  \};' % re.escape(_name), js, re.S)
       if _name else None)
_body = _hd.group(1) if _hd else ""
check("D3 the terminal handler clears the running marker (setRunning … false)",
      bool(_body) and re.search(r"setRunning\([^)]*,\s*false\s*\)", _body) is not None,
      _body[:160])
check("D4 the terminal handler belles a turn that ended on ANOTHER session",
      "markDone(" in _body)

print()
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
