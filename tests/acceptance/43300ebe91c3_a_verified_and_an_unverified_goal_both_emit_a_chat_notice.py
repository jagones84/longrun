#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a verified (and unverified) goal SAYS so in the chat.) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""43300ebe91c3 — a verified (and unverified) goal SAYS so in the chat.

WHY: a verified goal silently disappeared (`goalVisible()` hides a `completed` goal)
and NOTHING was written in the chat. The owner `_goal_end` now publishes
`goal.verified` / `goal.unverified` in addition to `goal.updated`, and the WebUI feed
renders both. Source-level pin (the DOM path is the browser probe's job).

Run: python3 tests/acceptance/43300ebe91c3_a_verified_and_an_unverified_goal_both_emit_a_chat_notice.py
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


def _read(rel):
    with open(os.path.join(REPO, rel), "r", encoding="utf-8") as fh:
        return fh.read()


http = _read(os.path.join("src", "longrun", "core", "httpapi.py"))
m = re.search(r"\ndef _goal_end\(.*?(?=\ndef )", http, re.S)
body = m.group(0) if m else ""
check("F0 _goal_end was located", bool(body))
check("F1 _goal_end publishes goal.verified", 'publish("goal.verified"' in body)
check("F2 _goal_end publishes goal.unverified", 'publish("goal.unverified"' in body)

feed = _read(os.path.join("webui", "assets", "app", "15-feed.js"))
check("F3 the feed listens for goal.verified",
      'addEventListener("goal.verified"' in feed)
check("F4 the feed listens for goal.unverified",
      'addEventListener("goal.unverified"' in feed)
check("F5 the verified and unverified lines are shown",
      "goal verified" in feed and "goal NOT verified" in feed)

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
