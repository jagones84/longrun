#!/usr/bin/env python3
"""d2cf2a4b5031 — telegram relay keeps the narration on the edited card, same text as the webui row

WHY: measured 2026-12-14 in `relay_tool`: the narration identity is the same
sentence the WebUI shows — but its nesting differs unless it is its own
message. Operator, 2026-12-15: "no voglio ciò che vedo da telegram sia
diverso" — the Telegram mirror must nest narration the same way the WebUI
thread does (narration row, then the work run), so `say` goes out as its OWN
message before the run, and the run's row carries no narration at all.

Fix: the call branch sends `say` as its own message BEFORE the run, then opens
the run with the row; a result edits the run message its row belongs to (the
narration message above it already carries the sentence and never moves).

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
# narration is its own message BEFORE the run; the run carries the clean row
check("A1 narration sent as its own message first",
      len(sent) == 2 and sent[0] == "<i>%s</i>" % NARR and "README.md" not in sent[0],
      str(sent)[:160])
check("A2 the run message carries the row (friendly label) and no narration",
      "Read <code>README.md</code>" in sent[1] and NARR not in sent[1],
      str(sent[1])[:120])

live.relay_tool({"kind": "tool.result", "tool": "fs.read", "ok": True,
                 "output": "# AGENTS.md — start here"})
check("A3 the row's RUN message is edited in place", len(sent) == 2 and len(edited) == 1)
check("A4 the edited run stays clean (narration already above it)",
      edited and NARR not in edited[0][1] and "# AGENTS.md" in edited[0][1],
      str(edited)[:160])

# a call without narration JOINS the open run (one message per run = the WebUI group)
live.relay_tool({"kind": "tool.call", "tool": "shell.exec",
                 "args": {"command": "echo x"}})
check("A5 a bare call joins the open run — no narration, no extra message",
      len(sent) == 2 and "echo x" in edited[-1][1], str(edited[-1:])[:160])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
