#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a refused send drops the optimistic user bubble so it is never re-painted.) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""3b25af0e0f0b — a refused send drops the optimistic user bubble so it is never re-painted.

WHY (measured 2026-12-29, operator screenshot): the operator sent a message at
TURN.7 during a restart. `08-slash-send.js` painted the YOU bubble BEFORE the
POST (`_pendingUserAdd` + `who("user", …)`), the POST failed, and the pending
entry was never dropped — so `05-transcript.js::_reconcilePendingUser` re-painted
the bubble on the next history load (the message "repasted at the end"). The
message reached nobody: absent from sessions/*.json, the journal, events.db and
the inbox.

Contract pinned here:
  A. a `_pendingDrop(sid, text)` helper exists and is exported;
  B. the send-failure path calls it and marks the bubble failed;
  C. `_pendingDrop` really removes the matching entry (node run).

Deterministic: source pins + a node eval, no model, no server.
Run: python3 tests/acceptance/3b25af0e0f0b_a_refused_send_drops_the_optimistic_user_bubble_so_it_is_never_re_painted.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail and not ok else ""))


trans = open(os.path.join(REPO, "webui", "assets", "app", "05-transcript.js"), encoding="utf-8").read()
send = open(os.path.join(REPO, "webui", "assets", "app", "08-slash-send.js"), encoding="utf-8").read()

check("A1 _pendingDrop is defined in 05-transcript.js", "function _pendingDrop(sid, text, id)" in trans)
check("A2 _pendingDrop is exported", "_pendingDrop," in trans)
check("A3 08-slash-send.js imports _pendingDrop", "_pendingDrop" in send and "from './05-transcript.js'" in send)
check("B1 the send-failure path calls _pendingDrop", "_pendingDrop(turnSession" in send)
check("B2 the failed bubble is marked", "sendfail" in send and '"failed"' in send)
check("B3 the failure still reports the error to the operator", "could not start the turn" in send)

# ---- D: the EVERY-TURN loop guards (2026-12-29 operator screenshot) ---------
check("D1 a pending snapshot is painted at most once",
      "p._painted" in trans and "if (p._painted)" in trans)
check("D2 a pending snapshot expires with age (120s) for ANY sid",
      "(_now - (p.ts || 0)) > 120" in trans)
check("D3 a failed queue item is flagged and never auto-flushed again",
      "q[0]._failed" in trans and "_failed: true" in trans)

node = shutil.which("node")
check("C0 node present for the helper execution", bool(node))
if node:
    js = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
function grab(name) {
  const i = src.indexOf('function ' + name + '(');
  if (i < 0) throw new Error('missing ' + name);
  let d = 0;
  for (let k = src.indexOf('{', i); k < src.length; k++) {
    if (src[k] === '{') d++;
    else if (src[k] === '}') { d--; if (!d) return src.slice(i, k + 1); }
  }
}
let _pendingUser = [{sid: 's1', text: 'hello world', ts: 1}, {sid: 's1', text: 'other', ts: 2}];
__FN__
_pendingDrop('s1', 'hello world');
console.log(JSON.stringify(_pendingUser));
"""
    fn = None
    i = trans.find("function _pendingDrop(sid, text, id)")
    if i >= 0:
        fn = trans[i:trans.find("\n}\n", i) + 3]
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
        f.write(js.replace("__FN__", fn or ""))
        jsfile = f.name
    p = subprocess.run([node, jsfile, os.path.join(REPO, "webui", "assets", "app", "05-transcript.js")],
                       capture_output=True, text=True, timeout=60)
    import json as _json
    try:
        left = _json.loads(p.stdout.strip() or "[]")
    except ValueError:
        left = None
    check("C1 _pendingDrop removes the matching entry",
          left is not None and len(left) == 1 and left[0].get("text") == "other",
          str(left) + " | " + (p.stderr or "")[:200])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) and RESULTS else 1)
