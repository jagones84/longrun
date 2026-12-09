#!/usr/bin/env python3
"""f949b6636c4f — the live chat.user bubble carries the same attachment chips as a reload

WHY (operator, 2026-12-09): "media in the msg box and send queue is reported only
as a path at the moment of actual sending … it must not differ between web app
and Telegram." The live `chat.user` echo stripped the attachment preamble and
passed `clean || d.text`, so a caption-less media turn painted the RAW
`- file: /path` block. A reload (10-session-actions) already rebuilt the clean
text + clickable chips, so the live and reloaded bubbles disagreed.

Run: python3 tests/acceptance/f949b6636c4f_the_live_chat_user_bubble_carries_the_same_attachment_chips_as_a_reload.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FEED = os.path.join(REPO, "webui", "assets", "app", "15-feed.js")
SEND = os.path.join(REPO, "webui", "assets", "app", "08-slash-send.js")
LOAD = os.path.join(REPO, "webui", "assets", "app", "10-session-actions.js")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


with open(FEED, encoding="utf-8") as f:
    UI = f.read()
with open(SEND, encoding="utf-8") as f:
    SRC = f.read()
with open(LOAD, encoding="utf-8") as f:
    RELOAD = f.read()

check("A1 the feed imports the ONE chip renderer + binder",
      "_attachmentChips" in UI.split("from './08-slash-send.js'")[0]
      and "_bindAttachmentChips" in UI.split("from './08-slash-send.js'")[0])
check("A2 the live chat.user handler no longer falls back to the raw preamble",
      'who("user", clean || d.text' not in UI)
check("A3 a caption-less media turn probes the CHIP PATHS for duplicates",
      "_userAttachmentsPresent(_sp.atts)" in UI)
check("A4 the live bubble inserts the same clickable chips",
      '_attachmentChips(_sp.atts)' in UI and "_bindAttachmentChips(_ub)" in UI)
check("A5 the reload renderer keeps the same chips (parity claim)",
      "_attachmentChips(_sp.atts)" in RELOAD and "_bindAttachmentChips(_ub)" in RELOAD)

if shutil.which("node"):
    js = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8");
const i = src.indexOf("function _userAttachmentsPresent(");
let d = 0, end = -1;
for (let k = src.indexOf("{", i); k < src.length; k++) {
  if (src[k] === "{") d++;
  else if (src[k] === "}" && --d === 0) { end = k + 1; break; }
}
const body = src.slice(i, end);
const chips = [{dataset: {path: "/tmp/photo.png"}}];
const document = {querySelectorAll: () => chips};
const fn = eval(body + "\n;_userAttachmentsPresent");
console.log(JSON.stringify({
  hit: fn([{value: "file: /tmp/photo.png"}]),
  miss: fn([{value: "file: /tmp/other.png"}]),
  none: fn([]),
  nonfile: fn([{value: "pasted words"}])
}));
"""
    jsfile = os.path.join(tempfile.mkdtemp(prefix="chatatt-"), "probe.js")
    with open(jsfile, "w", encoding="utf-8") as f:
        f.write(js)
    proc = subprocess.run(["node", jsfile, FEED], capture_output=True,
                          text=True, timeout=30)
    try:
        J = json.loads(proc.stdout.strip() or "{}")
    except ValueError:
        J = {}
    check("B1 an already-rendered chip is found by its path", J.get("hit") is True, J)
    check("B2 a different path is not a duplicate", J.get("miss") is False, J)
    check("B3 no attachment is not 'present'", J.get("none") is False, J)
    check("B4 a non-file attachment is not matched as a chip", J.get("nonfile") is False, J)
else:
    print("SKIP js: node is not installed (the executed helper check cannot run here)")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
