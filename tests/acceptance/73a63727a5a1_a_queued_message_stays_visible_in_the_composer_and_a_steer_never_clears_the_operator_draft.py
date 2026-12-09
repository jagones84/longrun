#!/usr/bin/env python3
"""73a63727a5a1 — a handed-off message leaves the composer.

2026-12-09 INTENT CHANGE (operator: sent steer/queue text must leave the box):
the 2026-12-08 keep-visible rule is SUPERSEDED — the queue strip's chip + count
(and the steer bubble) are the reminders. Updated for this INTENDED change.

Operator (2026-12-08), verbatim: "if i put a message in queue and an agent steer to
you back my message gets lost temporally from the bar above msg box but it has not
sent yet — strange — or is it sent but queued? (but if queued still shall remain in
msg box?)".

Traced (08-slash-send.js, the BUSY branch): when a turn or a compaction owns the
session, the message is appended to the queue (`enqueueMsg` -> `_q().push` +
`_qSave()` + `renderQueue()`) and THEN the composer was wiped by the one line
  `inp.value = ""; ... _draftClear(sessionId); return;`
That line made the bar above the message box go EMPTY while the text was alive in
the queue — exactly the "my message gets lost from the bar" symptom. The answer to
his question is therefore: SENT + QUEUED, not lost.

Three rules pinned here, as text on the shipped JS (no browser):
  A. handoff clears the composer AND its draft, on BOTH legs (queue + steer);
     the durable queue (steerNow fronts it and aborts) is the surviving copy;
  B. a flush of a queued item never clears somebody else's draft;
  C. a STEER releases the box at handoff (the bubble is its record); only the
     chip ⇢ path (steerQueued) never touches the box, which may hold new text.

The busy branch is delimited by its own condition and the `return` that closes it at
that indentation, so an inner `return` (the steer sub-branch) cannot truncate it.

Deterministic. Run: python3 tests/acceptance/73a63727a5a1_...py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


P = os.path.join(REPO, "webui", "assets", "app", "08-slash-send.js")
with open(P, encoding="utf-8") as fh:
    SRC = fh.read()


# The busy branch: from its condition up to the `return` that closes it AT ITS OWN
# indentation (4 spaces), so the steer sub-branch's deeper `return` cannot end it.
# NOTE the file holds TWO occurrences of this condition (the `/plan`-command branch at
# ~292 and the real composer branch at ~376): the composer one is the LAST, and it is
# the one that queues, steers and returns — anchor on that.
COND = "if (turnSSE[sessionId] || compactionActive(sessionId)) {"
start = SRC.rfind(COND)
end = SRC.find("\n    return;\n  }", start)
check("A1 the busy (queue/steer) branch is locatable", start >= 0 and end > start)
B = SRC[start:end] if (start >= 0 and end > start) else ""

# ---- A. handoff clears the composer (queue leg AND steer leg) ------------
# 2026-12-09: supersedes the keep-visible rule — the chip + count (queue) and
# the bubble (steer) are the reminders; the draft is dropped so it can never
# put the text back.
check("A2 the branch really queues the message (so it is NOT lost)",
      "enqueueMsg(" in B, "enqueueMsg present" if "enqueueMsg(" in B else "ABSENT")
_dc = re.findall(r"_draftClear\(", B)
check("A3 handoff clears the composer draft (queue + steer legs)",
      len(_dc) >= 2,
      ("%d _draftClear call(s) in the busy branch" % len(_dc)) if len(_dc) < 2 else "draft released on both legs")
_wipe = re.findall(r'inp\.value\s*=\s*""', B)
check("A4 the busy branch releases the box on handoff",
      len(_wipe) >= 2,
      ("%d wipe(s) found" % len(_wipe)) if len(_wipe) < 2 else "box released on both legs")

# ---- C. a STEER releases the box; only the chip ⇢ path leaves it alone ----
# INTENT CHANGE 2026-12-09 (operator: steer interrupts and takes over): the
# steer sub-branch fronts the queue and aborts (steerNow) instead of posting
# an inject. The box release is unchanged. Updated, not weakened.
_steer = B.find('steerNow(')
check("C1 the steer sub-branch fronts the queue and aborts (no inject post)",
      _steer >= 0 and '/api/chat/steer' not in B,
      "steerNow present" if _steer >= 0 else "ABSENT")
_else = B.find("} else {", _steer) if _steer >= 0 else -1
_seg = B[_steer:_else] if (_steer >= 0 and _else > _steer) else ""
check("C2 the steer handoff releases the box (the bubble is its record)",
      bool(_seg) and re.search(r'inp\.value\s*=\s*""', _seg) is not None
      and "_draftClear(" in _seg,
      "steer leaves the text in the box" if not re.search(r'inp\.value', _seg or "") else "steer releases the box")

# ---- B. a flush of a queued item never clears somebody else's draft -------
Q = os.path.join(REPO, "webui", "assets", "app", "05-transcript.js")
with open(Q, encoding="utf-8") as fh:
    TR = fh.read()
flush = re.search(r"function flushQueue\(sid\) \{(.*?)\n\}", TR, re.DOTALL)
check("B1 flushQueue is locatable", bool(flush))
F = flush.group(1) if flush else ""
# The rule is about SOMEBODY ELSE'S draft, not about the flush never touching the box.
# 2026-12-08 (operator: *"if i send the queued message it doesn't disappear from the
# msg box"*): the text typed into the box and then queued STAYS there while it waits,
# and MUST go away the moment the flush really sends it — so a flush may clear, but
# only a box that still holds exactly that message. An unconditional wipe is the bug.
check("B2 flushQueue clears ONLY a box holding exactly the flushed text",
      ("inp.value" not in F and "_draftClear" not in F)
      or ("_mine" in F and "_before" in F),
      "flush wipes the composer without comparing what it holds")
check("B3 flushQueue only sends when the session is idle and on screen",
      "sessionId !== s" in F and "turnSSE[s]" in F)

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
