#!/usr/bin/env python3
"""824565321324 - ONE sparkle per subagent role drafts BOTH textboxes.

Operator: "why two buttons automate in the subagents panel? one shall make both the
edits textboxes". Measured (17-settings-window.js, subRenderRoles): each role card
mounted TWO sparkles — `subagent.brief` (field: the brief textarea) and
`subagent.trigger` (field: the trigger textarea). The fix removes the trigger sparkle
and gives the surviving ONE an onText handler that fills BOTH boxes (the subagent
draft contract already carries a `trigger` field — subDraftAgent reads it).

Pinned: exactly ONE mountSparkle per role card; the surviving surface is
`subagent.brief`; its handler writes both textareas and persists through the same
inline oninput() paths.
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


P = os.path.join(REPO, "webui", "assets", "app", "17-settings-window.js")
with open(P, encoding="utf-8") as fh:
    SRC = fh.read()

i = SRC.find("function subRenderRoles")
j = SRC.find("function subAddRole", i)
check("A1 subRenderRoles is locatable", i >= 0)
seg = SRC[i:j if j > 0 else i + 6000]

briefs = len(re.findall(r'mountSparkle\(row,\s*"subagent\.brief"', seg))
trigs = len(re.findall(r'mountSparkle\(row,\s*"subagent\.trigger"', seg))
check("B1 exactly ONE brief sparkle per role card", briefs == 1, str(briefs))
check("B2 the trigger sparkle is GONE", trigs == 0, str(trigs))
check("B3 the surviving sparkle drafts BOTH boxes (handler writes ta AND tg)",
      re.search(r"ta\.value\s*=", seg) is not None
      and re.search(r"tg\.value\s*=", seg) is not None
      and "onText" in seg)
check("B4 both writes persist through the inline oninput paths",
      re.search(r"ta\.oninput\(\)", seg) is not None
      and re.search(r"tg\.oninput\(\)", seg) is not None)

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
