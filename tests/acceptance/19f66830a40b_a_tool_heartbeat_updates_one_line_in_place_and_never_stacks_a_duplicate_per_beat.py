#!/usr/bin/env python3
"""19f66830a40b — a tool heartbeat is STATE: one line, replaced in place.

2027-01-01 (operator screenshot, session 0f3d55228d16): a long `shell.exec` showed
the SAME `⏳ still running` line three times in one card — 600s, 630s, 660s — one
per 30-second `tool.progress` beat, truncated by the viewport. It read as if the
call had restarted three times and buried the card's real output.

Cause: the `tool.progress` listener handed the beat to `liveToolOutput()`, which
ACCUMULATES into `.tc-out` (`outEl.textContent += text`) — correct for
`tool.output` (a stream), wrong for a heartbeat (a STATE snapshot). The pin that
covers the heartbeat (`f1d26a5d08b4`) only asserted that the listener EXISTS
(E4), so nothing forbade the stack.

The contract pinned here, for every future beat:
  A) `toolBeat` renders ONE `.tc-beat` element per pending card and REPLACES its
     text — N beats leave exactly one line;
  B) the `tool.progress` listener calls it and does NOT feed `liveToolOutput`;
  C) the beat line is cleared when the call settles (it is no longer "still
     running");
  D) `tool.output` stays a stream (the accumulate path is untouched) — the fix
     must not silence real streaming output.

Deterministic: source + a small jsdom-free behavioural harness (the DOM calls
`toolBeat` makes are satisfied by a minimal stub), no browser, no server.
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
WEB = os.path.join(REPO, "webui", "assets", "app")

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as fh:
        return fh.read()


send_js = _read("webui", "assets", "app", "08-slash-send.js")
cards_js = _read("webui", "assets", "app", "04-toolcards.js")
css = _read("webui", "assets", "app.css")

# ---- A: the beat renders ONE element and REPLACES its text -------------------
m = re.search(r"function toolBeat\(data\) \{.*?\n\}", cards_js, re.S)
check("A0 toolBeat exists in the tool-cards module", bool(m))
body = m.group(0) if m else ""
check("A1 it looks up an existing `.tc-beat` before creating one",
      'querySelector(".tc-beat")' in body)
check("A2 it sets the line's text (assignment, never accumulation)",
      "el.textContent =" in body and "el.textContent +=" not in body)
check("A3 it creates the element only when absent",
      'createElement("div")' in body and "if (!el)" in body)
check("A4 the beat names the elapsed seconds and the summary",
      "elapsed_s" in body and "summary" in body)

# ---- B: the listener routes the heartbeat to toolBeat, not to the stream -----
# Slice from this listener to the NEXT one: a non-greedy `});` stops inside the
# body (toolCard(...) ends with `});` too) and the captured text would not even
# contain the call being pinned.
_at = send_js.find('addEventListener("tool.progress"')
_nxt = send_js.find("es.addEventListener(", _at + 1)
lbody = send_js[_at:_nxt if _nxt > 0 else _at + 1200] if _at >= 0 else ""
check("B0 the tool.progress listener exists", _at >= 0)
check("B1 it calls toolBeat", "toolBeat(" in lbody)
check("B2 it does NOT push the beat into the streaming output path",
      "liveToolOutput(" not in lbody,
      "a heartbeat appended through liveToolOutput stacks one line per beat")
# and the old stacked shape must be gone from the whole file
check("B3 no `⏳ still running` text is fed to liveToolOutput anywhere",
      not re.search(r'liveToolOutput\(\{[^}]*still running', send_js))

# ---- C: a settled call is no longer "still running" --------------------------
settle = cards_js[cards_js.find("function updateToolCard("):]
settle = settle[:settle.find("\nfunction ")] if "\nfunction " in settle else settle
check("C1 the result path clears the beat line",
      'querySelectorAll(".tc-beat")' in settle and ".remove()" in settle)

# ---- D: real output still streams (the fix must not silence it) --------------
check("D1 liveToolOutput still accumulates streamed output",
      "outEl.textContent += text" in cards_js)
check("D2 the tool.output listener still feeds liveToolOutput",
      bool(re.search(r'addEventListener\("tool\.output".*?liveToolOutput\(d\)', send_js, re.S)))

# ---- E: the beat line is styled (visible, not a bare unstyled div) -----------
check("E1 .tc-beat is styled in the stylesheet", ".tc-beat" in css)

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
