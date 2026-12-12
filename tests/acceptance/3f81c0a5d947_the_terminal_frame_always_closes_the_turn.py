#!/usr/bin/env python3
"""3f81c0a5d947 — the turn's TERMINAL frame must never be dropped

WHY (operator report 2026-12-12):

  "you never exit from an end goal session, you were still running indefinitely —
   why do you remain in run mode after goal completion? with no goal achieved message
   sent. i had to reload window to fix"

Measured: `chat_attach_gen` is the ONLY producer of `event: done` (httpapi.py, two
yields), and the LIVE turn stream closes with `q.put(None)` while `turn_end` is
called with `publish_done=False`. So the terminal frame the browser needs is
`chat.stream.end` — and the client drops it here:

    if (chan._lrTurn && d.turn_id && d.turn_id !== chan._lrTurn) return;   // 15-feed.js:720

`chat.stream.end` is published AFTER `event_log.set_turn_event_context(None, None)`
(httpapi.py:1098), so its `turn_id` is either absent or a DIFFERENT turn's. When it
is different, the guard discards the frame and `done` is never emitted: the page
stays in run mode forever and only a reload clears it.

A terminal frame is not a transcript row — dropping it cannot prevent a mis-paint,
it can only strand the UI. The turn guard must not apply to terminal kinds.

Run: python3 tests/acceptance/3f81c0a5d947_the_terminal_frame_always_closes_the_turn.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, 'src'))

PASS, FAIL = [], []


def check(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print(("%-5s " % ("PASS" if ok else "FAIL")) + name
          + (("  [" + str(detail)[:180] + "]") if detail else ""))


JS = os.path.join(REPO, 'webui', 'assets', 'app', '15-feed.js')
PY = os.path.join(REPO, 'src', 'longrun', 'core', 'httpapi.py')

check('A0 the feed renderer exists', os.path.exists(JS), JS)
check('A1 the turn endpoint exists', os.path.exists(PY), PY)

js = open(JS, encoding='utf-8').read() if os.path.exists(JS) else ""
py = open(PY, encoding='utf-8').read() if os.path.exists(PY) else ""

# ---------------------------------------------- the backend really sends it late
check('B1 the backend publishes chat.stream.end', 'chat.stream.end' in py)
_i_ctx = py.find('set_turn_event_context(None, None)')
_i_end = py.find('"chat.stream.end"')
# The terminal frame must be UNCONDITIONAL: `if turn_id:` skipped it entirely on
# a turn with no id, and nothing else publishes a terminal for the live stream
# (`turn_end` runs with publish_done=False), so the page stayed in run mode.
check('B2 the terminal frame is published UNCONDITIONALLY',
      bool(re.search(r'publish\("chat\.stream\.end"', py))
      and not re.search(r'if turn_id:\s*\n\s*publish\("chat\.stream\.end"', py),
      'a `if turn_id:` guard skips the only terminal frame')
check('B3 the live stream does NOT publish chat.done (publish_done=False)',
      'publish_done=False' in py)

# -------------------------------------------- the client must treat it terminal
m = re.search(r"if \(chan\._lrTurn[^;]*?\)\s*return;", js, re.S)
check('C1 the turn guard exists', m is not None, m.group(0)[:120] if m else "")
_near = js[max(0, m.start() - 400):m.start() + 260] if m else ""
check('C2 the guard does NOT drop terminal kinds',
      ('TERMINAL' in _near) or ('terminal' in _near),
      'a terminal frame stranded the UI in run mode')
check('C3 chat.stream.end closes the turn on the client',
      'chat.stream.end' in js and '_lrDone' in js)

check('C4 a named TERMINAL set exists in the renderer',
      '_TURN_TERMINAL' in js,
      'the fix introduces it so the guard can exempt terminal kinds')

idx = js.find('if (kind === "chat.stream.end")')
block = js[idx:idx + 400] if idx >= 0 else ""
check('C5 the terminal branch emits done without a turn_id condition',
      bool(block) and '_lrDone' in block and 'turn_id' not in block, block[:200])

print()
print('%d/%d PASS' % (len(PASS), len(PASS) + len(FAIL)))
sys.exit(0 if not FAIL else 1)
