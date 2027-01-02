#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a fold that shrinks the transcript never arms the bottom pin, and the) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""7d94f6c8598a — a fold that shrinks the transcript never arms the bottom pin, and the
settle chain yields to a reader who scrolled away.

WHY (operator, 2026-12-17: "i click on it and collapse and then open again and try to scroll
 the thread it does not work", screenshots of the Compact group in the transcript).

Reproduced in Chrome (chrome-devtools MCP, fixture with the app's own rules
app.css `#log > .tgroup { content-visibility: auto; contain-intrinsic-size: auto 320px }`
plus the real `_jumpLogToBottom` / `_pinLogBottom`, the real scroll listener and the real
delegated `toggle` listener). Short post-compaction transcript, 3 groups, clientHeight 1249:

    reader mid-thread  st=1200 sh=2730  _stick=false  _nearBottom()=false
    collapse the head  st=   0 sh=1249  _stick=TRUE   _nearBottom()=true   <-- the defect
    re-open it         st=1481 sh=2730  _stick=true   (pinned away from the reader)

DEFECT A (23-layout-boot.js): the scroll listener called `_setStick(_nearBottom())` on
EVERY scroll event. A fold shrinks #log, the browser CLAMPS scrollTop to the new maximum
and fires `scroll` — so the clamp was read as "the reader is at the bottom", stick flipped
ON while they were mid-transcript, and the re-open then pinned them to the end. A scroll
whose HEIGHT shrank is layout, not a reader gesture: only a non-shrinking scroll speaks.

DEFECT B (03-pwa.js): `_jumpLogToBottom`'s settle chain writes `scrollTop = scrollHeight`
on every one of up to 60 frames. A reader who scrolls away during the settle is dragged
back (measured: the chain re-wrote 1481 four frames after the reader asked for 641). The
chain now remembers the position IT wrote (`_mine`) and yields as soon as scrollTop drops
below it while the height is not shrinking; it reports that as done(false), and the caller
must not arm stick again (10-session-actions.js).

Contract:
  A the scroll listener judges stick only when the height did not shrink
  B the geometry re-measure stays coalesced per frame (no per-event updateJump)
  C the settle chain yields to the reader and reports done(false)
  D the history-rebuild fallback does not re-arm stick on an aborted settle
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


PWA = _read("webui", "assets", "app", "03-pwa.js")
BOOT = _read("webui", "assets", "app", "23-layout-boot.js")
SESS = _read("webui", "assets", "app", "10-session-actions.js")

_li = BOOT.find('$("log").addEventListener("scroll"')
LISTENER = BOOT[_li:_li + 900] if _li >= 0 else ""
_ji = PWA.find("function _jumpLogToBottom")
JUMP = PWA[_ji:_ji + 2000] if _ji >= 0 else ""

# ---- A. a shrink clamp must not arm the bottom pin -------------------------
check("A1 the scroll listener is locatable", bool(LISTENER), BOOT[:80])
check("A2 the stick verdict is taken ONLY when scrollHeight did not shrink",
      "if (log.scrollHeight >= _logSh) _setStick(_nearBottom());" in LISTENER,
      LISTENER[:400])
check("A3 the height watermark is maintained",
      "let _logSh = 0;" in BOOT and "_logSh = log.scrollHeight;" in LISTENER)
check("A4 the unguarded verdict is gone (no clamp reads as 'at the bottom')",
      re.search(r"^\s*_setStick\(_nearBottom\(\)\); _scheduleJump\(\);", LISTENER, re.M) is None,
      "still unguarded")

# ---- B. the measure stays coalesced (performance invariant kept) -----------
check("B1 the geometry re-measure is still one per frame",
      "_scheduleJump();" in LISTENER
      and "_setStick(_nearBottom()); updateJump();" not in LISTENER)
check("B2 the reading position is still saved",
      "_saveChatScrollState(sessionId, log.scrollTop)" in LISTENER)

# ---- C. the settle chain yields to the reader ------------------------------
check("C1 the chain remembers the position IT wrote",
      "_mine = -1" in JUMP and "_mine = log.scrollTop;" in JUMP, JUMP[:700])
check("C2 a smaller scrollTop with a non-shrinking height aborts the chain",
      re.search(r"log\.scrollTop < _mine - 1\s*&&\s*log\.scrollHeight >= _h", JUMP) is not None,
      JUMP[:900])
check("C3 the abort reports done(false) so the caller cannot arm stick",
      re.search(r"if \(done\) done\(false\);\s*\n\s*return;", JUMP) is not None, JUMP[:1200])
check("C4 the chain is still bounded (no unbounded rAF storm)",
      re.search(r"_quiet < 3 && \+\+n < \d+", JUMP) is not None)

# ---- D. the caller honours an aborted settle -------------------------------
check("D1 the rebuild fallback does not arm stick after an aborted settle",
      "_jumpLogToBottom((ok) => { if (ok !== false) _setStick(true); })" in SESS, SESS[400:800])
check("D2 the old unconditional arming is gone",
      "_jumpLogToBottom(() => _setStick(true))" not in SESS, "old shape still present")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
