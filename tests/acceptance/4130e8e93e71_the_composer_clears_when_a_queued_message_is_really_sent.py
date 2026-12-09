#!/usr/bin/env python3
"""4130e8e93e71 — the composer empties when the message is handed off.

Operator, verbatim: *"if i send the queued message it doesn't disappear from the
msg box!!!! error very severe fix it!"*

The rule has three halves and this pin asserts all three, as text on the shipped JS:

  A. ON HANDOFF, THE BOX IS RELEASED. `send()`'s busy branch enqueues (or steers)
     and then clears the box AND its draft. 2026-12-09 INTENT CHANGE (operator:
     "sending message to the chat doesnt make it disappear in the msg box!
     steer and queue. fix"): the old A ("while queued the text stays visible",
     2555bbad) is SUPERSEDED — the queue strip's chip + count badge (and the
     steer bubble) are the visible reminders, so the box no longer duplicates
     them. Updated for this INTENDED change, not weakened to land a branch.
  B. ON A SUCCESSFUL FLUSH, THE COMPOSER IS RELEASED. `flushQueue` sends the item
     with `send(it.raw, it.text, it.atts)`; `send()` clears the box's VALUE but its
     DRAFT only when `text === undefined` (08-slash-send.js:452) — a flushed item
     never is — so the saved draft put the text straight back. The clear belongs in
     flushQueue, right before that call.
  C. A FAILED FLUSH RESTORES. The item goes back to the queue and the text back into
     the box, so a failed send never eats what the operator typed.
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
APP = os.path.join(REPO, "webui", "assets", "app")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def read(name):
    with open(os.path.join(APP, name), encoding="utf-8") as fh:
        return fh.read()


def fn_body(src, sig, maxlen=40000):
    """Body by brace counting — a `\\n}` regex stops at the first nested close."""
    i = src.find(sig)
    if i < 0:
        return ""
    j = src.find("{", i)
    if j < 0:
        return ""
    depth = 0
    for k in range(j, min(len(src), j + maxlen)):
        if src[k] == "{":
            depth += 1
        elif src[k] == "}":
            depth -= 1
            if depth == 0:
                return src[j:k + 1]
    return src[j:j + maxlen]


SEND_JS = read("08-slash-send.js")
TR_JS = read("05-transcript.js")

SEND = fn_body(SEND_JS, "async function send(text, display, atts)")
FLUSH = fn_body(TR_JS, "function flushQueue(sid)")

# ---- A: the box is released ON HANDOFF (enqueue or steer) ----------------
# 2026-12-09 INTENT CHANGE supersedes 2555bbad keep-visible: the queue strip's
# chip + count (and the steer bubble) are the reminders; the box is freed for
# the next message the moment the current one is handed off. The durable queue
# (localStorage; steerNow fronts it and aborts) is the surviving copy; the draft
# is dropped so it can never put the text back (the 2026-12-08 severe bug).
# The SAME guard opens the `/plan` branch earlier in send(); the queue/steer
# decision is the LAST one.
_B = SEND.rfind("if (turnSSE[sessionId] || compactionActive(sessionId)")
_E = SEND.find("let msg = raw;", _B) if _B >= 0 else -1
BUSY = SEND[_B:_E] if (_B >= 0 and _E > _B) else ""
check("A1 the busy branch is still there (queue/steer decision)", bool(BUSY))
check("A2 the busy branch enqueues the message", "enqueueMsg(" in BUSY)
check("A3 the queue branch clears the box right after enqueue",
      BUSY.find('inp.value = ""', BUSY.find("enqueueMsg(")) > BUSY.find("enqueueMsg(") > -1,
      "the box must be released once the queue owns the message")
check("A4 the queue branch drops the draft too (else it restores the text)",
      BUSY.count("_draftClear(") >= 1, BUSY.count("_draftClear("))
check("A5 the steer branch interrupts: front of queue + abort before the box clears",
      # INTENT CHANGE 2026-12-09 (operator: steer interrupts and takes over): the
      # fire-and-forget inject POST is replaced by steerNow (front + abort); the
      # box still clears right after handoff. Updated, not weakened.
      'steerNow({ raw: _rawMsg' in BUSY
      and BUSY.find('steerNow(') < BUSY.find('inp.value = ""'),
      "a steered message must leave the box like a queued one")
_SQ = TR_JS.find("function steerQueued")
_FQ = TR_JS.find("function flushQueue(sid)", _SQ if _SQ >= 0 else 0)
_SQB = TR_JS[_SQ:_FQ] if (_SQ >= 0 and _FQ > _SQ) else ""
check("A6 steerQueued (chip ⇢) interrupts through the same door, box untouched",
      bool(_SQB) and "inp.value" not in _SQB and "steerNow(it)" in _SQB)

# ---- B: a successful flush RELEASES the composer ----------------------------
check("B1 flushQueue still sends the item",
      re.search(r"send\(it\.raw,\s*it\.text,\s*it\.atts\)", FLUSH) is not None)
check("B2 flushQueue empties the box on that send", 'inp.value = ""' in FLUSH)
check("B3 flushQueue clears the DRAFT too (the half send() never does)",
      "_draftClear(" in FLUSH)
check("B4 the draft helpers are imported by 05-transcript",
      re.search(r"import \{[^}]*_draftClear[^}]*\} from '\./04-toolcards\.js'", TR_JS) is not None)
# The box is only emptied when it still carries EXACTLY the flushed text: what the
# operator typed AFTER enqueuing belongs to them, not to the flush.
check("B5 only a box holding exactly this text is emptied",
      "_before.trim() === String(it.text" in FLUSH)
check("B6 a box holding something else is left alone",
      re.search(r"if \(_mine\)", FLUSH) is not None
      and re.search(r"if \(_mine\)\s*\{[\s\S]{0,200}inp\.value = \"\"", FLUSH) is not None)

# ---- C: a FAILED flush restores text and queue item -------------------------
check("C1 the send promise is inspected", re.search(r"\.catch\(", FLUSH) is not None)
check("C2 the item goes back to its place in the queue", "qq.unshift(" in FLUSH)
check("C3 the text goes back into the box", "_before" in FLUSH and "inp.value = _before" in FLUSH)

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
