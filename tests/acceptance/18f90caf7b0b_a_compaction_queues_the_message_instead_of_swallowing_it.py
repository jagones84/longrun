#!/usr/bin/env python3
"""18f90caf7b0b — a message typed while a COMPACTION runs must be QUEUED, never sent into
a compacting session and never lost.

Operator, 2026-12-08: *"i send message in msg box while compacting and it disappeared not
good it s a sequential first compact then the message qeuqed (compaction during, all
message are qeueud). not distruptive . fix"* — i.e. compaction first, the messages typed
meanwhile wait their turn, and nothing the operator wrote is ever destroyed.

Measured cause (two holes on the same path, both in the send decision):

  1. The composer's busy test was `turnSSE[sessionId]` — a TURN handle. A compaction is
     not a turn: `compactNow()` (the Context panel button) set no client state at all, and
     the server registers the compaction in `_ACTIVE_CHAT` only when `compact_session`
     finally runs, i.e. AFTER the POST waited for the session's turn lock. In that window
     the page believed the session was IDLE and `send()` took the normal path: it cleared
     the box and opened a real turn on a session that was about to be rewritten by the
     compaction. What the operator wrote then had no queue entry to survive in.
  2. Nothing drained the queue when the COMPACTION (not a turn) ended, so a message that
     did reach the queue could sit there with no turn to flush it.

Locked here:
  * a compaction is a per-session BUSY state (`compactionActive`) tracked next to the turn
    state it belongs with, and it is a COUNTER so two overlapping compactions (an auto
    one starting while a manual one runs) can never clear the flag early;
  * while it is set, `send()` QUEUES — it never starts a turn and never steers (a steer
    needs a running turn; a compaction has none);
  * every message typed meanwhile accumulates in the SAME durable per-session queue;
  * when the compaction ends the queue is drained, guarded by the same rule as any other
    flush (only this session, only when no turn is live);
  * the operator is TOLD (a toast), which is what "not disruptive" asks for — the strip's
    count badge stays the silent, always-visible half.

Deterministic: no live model, no network, no server.
Run: python3 tests/acceptance/18f90caf7b0b_a_compaction_queues_the_message_instead_of_swallowing_it.py
"""
import io
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read_spa(root):
    """index.html plus the extracted assets as one source string.

    The asset list is parsed from index.html itself (the <link> stylesheet and the
    ordered /assets/app/*.js module tags), wrapped in <style>/<script> tags so the text
    mirrors the pre-split inline layout.
    """
    with io.open(os.path.join(root, "webui", "index.html"), encoding="utf-8") as f:
        html = f.read()
    parts = [html]
    for rel in re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', html):
        if not (rel.endswith(".css") or "/assets/app/" in rel):
            continue
        p = os.path.join(root, "webui", rel.lstrip("/"))
        if os.path.exists(p):
            with io.open(p, encoding="utf-8") as f:
                body = f.read()
            wrap = "script" if rel.endswith(".js") else "style"
            parts.append("<%s>\n%s</%s>" % (wrap, body, wrap))
    return "\n".join(parts)


HTML = _read_spa(REPO)
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)[:240]) if detail else ""))


def between(text, start, end):
    i = text.find(start)
    return text[i:text.find(end, i)] if i >= 0 else ""


SEND = between(HTML, "async function send(", "/* JAG-431r8: ONE binder for the turn's")
FEED = between(HTML, "function compactBarShow(", "function composerBusy()")
COMPACTNOW = between(HTML, "async function compactNow(", "/* ---- plan / tasks ---- */")
FLUSH = between(HTML, "function flushQueue(sid)", "/* ---- JAG-278/279: composer extras")


# --- A: the busy state exists, lives with the turn state, and is a COUNTER ---
check("A1 the compaction busy state is tracked beside the turn state (15-feed.js)",
      "function compactionBegin(" in FEED and "function compactionEnd(" in FEED
      and "function compactionActive(" in FEED)
check("A2 it is a COUNTER, not a boolean (two overlapping compactions cannot cancel)",
      re.search(r"compactionBusy\[[^\]]+\]\s*=\s*\(?\s*compactionBusy\[[^\]]+\]\s*\|\|\s*0\s*\)?\s*\+\s*1",
                HTML) is not None,
      "no increment found")
check("A3 it never goes negative and is dropped at zero (no leak across sessions)",
      "<= 0" in FEED or "> 0" in FEED)

# --- B: the send decision treats a compaction as busy ----------------------
check("B1 send() asks the ONE busy predicate, not a raw turn handle",
      "busyFor(sessionId)" in SEND or "compactionActive(sessionId)" in SEND,
      SEND[:200])
check("B2 the queue branch is entered when a compaction runs",
      SEND.find("compactionActive(sessionId)") >= 0
      and SEND.find("if (turnSSE[sessionId]") < SEND.find("enqueueMsg("),
      "the compaction condition must reach the queue branch")
check("B3 steer is impossible while ONLY a compaction runs (there is no turn to steer)",
      "compactionActive(sessionId)" in SEND
      and re.search(r"!compactionActive\(sessionId\)[^\n]*steer", SEND) is not None,
      "the steer branch is not guarded by the compaction state")

# --- C: queued while compacting, and told about it (non-disruptive) ---------
check("C1 the message really lands in the durable per-session queue",
      "enqueueMsg({ raw: _rawMsg" in SEND)
# C2 looks INSIDE the queue branch. `send()` has EARLIER branches (a document
# command, a UI command) that also clear the box right after their own enqueue, so
# a plain "first clear in send()" comparison matched the wrong one and could never
# pass; the invariant is that the box still holds the text when the queue item —
# the only copy that survives — is created.
# 2026-12-09: the queue leg is the `else` after the steer `if` — the steer leg has
# its OWN handoff clear now (a steered message leaves the box at handoff), which
# must not count against the queue leg. Slice from the `else`, not the guard.
_ENQ = SEND.find("enqueueMsg({ raw: _rawMsg")
_BUSY = SEND.rfind("if (turnSSE[sessionId]", 0, _ENQ)
_ELSE = SEND.rfind("} else {", 0, _ENQ)
check("C2 the box is cleared only AFTER the item is queued",
      _ENQ > 0 and _BUSY > 0 and _ELSE > _BUSY
      and 'inp.value = ""' not in SEND[_ELSE:_ENQ]
      and SEND.find('inp.value = ""', _ENQ) > _ENQ,
      "the box must still hold the message when the queue item is created")
check("C3 the operator is told it will run after the compaction",
      re.search(r"toast\(\s*\"[^\"]*compaction", SEND) is not None
      or re.search(r"toast\(\s*\"[^\"]*compact", SEND) is not None)

# --- D: the compaction's END drains the queue ------------------------------
check("D1 the compaction's own end path flushes (not only a turn's `done`)",
      "flushQueue(" in FEED and "compactionEnd(" in FEED,
      "compactionEnd must be the one door that also drains")
check("D2 the flush keeps its guard: same session, no live turn",
      "if (sessionId !== s || turnSSE[s]) return;" in FLUSH)
check("D3 one item at a time, the rest keeps waiting",
      "const it = _qNorm(q.shift()); _qSave(s); renderQueue();" in FLUSH)

# --- E: every compaction entry point feeds the SAME state ------------------
check("E1 the manual button brackets its request",
      "compactionBegin(" in COMPACTNOW and "compactionEnd(" in COMPACTNOW,
      "compactNow must bracket the POST")
check("E2 the auto path (feed events) does too",
      HTML.count("compactionEnd(") >= 3,
      HTML.count("compactionEnd("))
check("E3 an aborted compaction also clears it (Stop must not leave the composer stuck)",
      "aborted" in COMPACTNOW)

print("\n%d/%d checks passed" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
