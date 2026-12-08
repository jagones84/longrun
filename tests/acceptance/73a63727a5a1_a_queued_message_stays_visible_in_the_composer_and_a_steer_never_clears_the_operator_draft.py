#!/usr/bin/env python3
"""73a63727a5a1 — a queued message stays visible; a steer never clears the draft.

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
  A. queuing does NOT clear the composer draft, and the busy branch has no
     unconditional `inp.value` wipe;
  B. a flush of a queued item never clears somebody else's draft;
  C. a STEER never touches the composer.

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

# ---- A. queuing does NOT wipe the composer --------------------------------
check("A2 the branch really queues the message (so it is NOT lost)",
      "enqueueMsg(" in B, "enqueueMsg present" if "enqueueMsg(" in B else "ABSENT")
_dc = re.findall(r"_draftClear\(", B)
check("A3 queuing does NOT clear the composer draft", not _dc,
      ("%d _draftClear call(s) in the busy branch" % len(_dc)) if _dc else "draft kept")
_wipe = re.findall(r'inp\.value\s*=\s*""', B)
check("A4 no unconditional `inp.value = \"\"` wipe inside the busy branch", not _wipe,
      ("%d wipe(s) found" % len(_wipe)) if _wipe else "no wipe")

# ---- C. a STEER never touches the composer --------------------------------
check("C1 the steer sub-branch posts to /api/chat/steer",
      '/api/chat/steer' in B, "steer post present" if '/api/chat/steer' in B else "ABSENT")
_steer = B.find('/api/chat/steer')
_seg = B[_steer:] if _steer >= 0 else ""
check("C2 the steer path writes no composer state at all",
      bool(_seg) and not re.search(r'inp\.value|_draftClear|_renderCmdChips', _seg),
      "steer touches the composer" if re.search(r'inp\.value|_draftClear', _seg) else "steer leaves the box alone")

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
