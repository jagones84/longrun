#!/usr/bin/env python3
"""d2cf2a4b5031 — telegram relay keeps the narration line on the edited card, same text as the webui row

WHY: measured 2026-12-14 in `relay_tool`: the `tool.call` branch rendered the
narration as a line above the card, but the `tool.result` branch rebuilt the
card text from `_tool_card` alone — the edit that marks the card ok/fail
DROPPED the narration, so on Telegram it vanished once the tool finished.
The operator wants the Telegram view to carry the same narration as the
WebUI row, not a different transcript.

Fix: the call branch stashes `say` in the `_open_cards` tuple and the result
branch re-prepends it to the edited card text.

Run: python3 tests/acceptance/d2cf2a4b5031_telegram_relay_keeps_the_narration_line_on_the_edited_card_same_text_as_the_webui_row.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.core.telegram import channel as CH  # noqa: E402

live = CH._Live(0)
live.verbose = True
sent = []
edited = []
live._send_card = lambda text: sent.append(text) or len(sent)
live._edit_card = lambda mid, text: edited.append((mid, text)) or True

NARR = "Now I'll read the first line of each file."
live.relay_tool({"kind": "tool.call", "tool": "fs.read",
                 "args": {"path": "README.md"}, "say": NARR})
check("A1 call card carries the narration", len(sent) == 1 and NARR in sent[0],
      str(sent)[:120])

live.relay_tool({"kind": "tool.result", "tool": "fs.read", "ok": True,
                 "output": "# AGENTS.md — start here"})
check("A2 card edited in place", len(sent) == 1 and len(edited) == 1)
check("A3 edited card keeps the narration", edited and NARR in edited[0][1],
      str(edited)[:160])

# a call without narration renders bare, as before
live.relay_tool({"kind": "tool.call", "tool": "shell.exec",
                 "args": {"command": "echo x"}})
check("A4 bare call stays bare", len(sent) == 2 and "running" in sent[1])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
