#!/usr/bin/env python3
"""4130e8e93e71 — the composer empties when the QUEUED message is really sent.

Operator, verbatim: *"if i send the queued message it doesn't disappear from the
msg box!!!! error very severe fix it!"*

The rule has three halves and this pin asserts all three, as text on the shipped JS:

  A. WHILE QUEUED, THE TEXT STAYS VISIBLE. `send()`'s busy branch enqueues and
     returns WITHOUT wiping the box (2555bbad). It must not come back.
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

# ---- A: a QUEUED message stays visible in the box ----------------------------
# The SAME guard opens the `/plan` branch earlier in send(); the queue/steer
# decision is the LAST one, and its slice ends at the line the branch falls through to.
_B = SEND.rfind("if (turnSSE[sessionId] || compactionActive(sessionId)")
_E = SEND.find("let msg = raw;", _B) if _B >= 0 else -1
BUSY = SEND[_B:_E] if (_B >= 0 and _E > _B) else ""
check("A1 the busy branch is still there (queue/steer decision)", bool(BUSY))
check("A2 the busy branch enqueues the message", "enqueueMsg(" in BUSY)
check("A3 the busy branch never wipes the box (2555bbad kept)",
      'inp.value = ""' not in BUSY and "_draftClear(" not in BUSY,
      "a clear came back into the queued branch")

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
