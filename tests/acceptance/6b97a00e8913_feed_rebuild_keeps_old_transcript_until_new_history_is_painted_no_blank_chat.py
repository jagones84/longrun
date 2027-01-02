#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (feed rebuild keeps old transcript until new history is painted.) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""6b97a00e8913 — feed rebuild keeps old transcript until new history is painted.

WHY: every chat.done on a turn this tab did not stream cleared #log BEFORE the
history fetch, so the chat sat blank for the whole round-trip and then
reappeared (operator: self-improvement notice blanks the chat). The clear must
happen at paint time (_paintHistoryStart, after the fetch), never eagerly.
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


src = open(os.path.join(REPO, "webui", "assets", "app", "15-feed.js")).read()
m = re.search(r"function _rebuildOnFeedDone\(sid\) \{(.*?)\n\}", src, re.S)
check("C1 _rebuildOnFeedDone exists", bool(m), "missing function")
body = m.group(1) if m else ""
check("C2 no eager innerHTML clear",
      'innerHTML = ""' not in body, body[:200])
check("C3 no eager tree reset",
      "_resetChatTree()" not in body, body[:200])
check("C4 still rebuilds via loadHistory",
      "loadHistory()" in body, body[:200])
paint = open(os.path.join(REPO, "webui", "assets", "app",
                           "10-session-actions.js")).read()
check("C5 paint-time clear still owned by _paintHistoryStart",
      "_paintHistoryStart" in paint and 'innerHTML = ""' in paint,
      "clear must run after fetch, before first paint")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
