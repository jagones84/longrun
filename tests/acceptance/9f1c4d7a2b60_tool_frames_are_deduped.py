#!/usr/bin/env python3
"""9f1c4d7a2b60 — ONE tool frame, ONE card: the turn channel dedupes by frame id.

MEASURED (operator, live transcript + screenshot): every command, every edit and
every observation appeared TWICE — `Edited subagents.yaml +1 −1` twice, `Write`
twice, `Observation` in pairs. Not two calls: ONE event painted twice.

The cause is two delivery paths into the SAME handlers:
  * `08-slash-send.js` attaches `tool.call`/`tool.result`/`tool.output` to the
    per-turn channel;
  * the page's ONE feed subscribes every `_TURN_FEED_KINDS` entry (which includes
    those three) and hands each frame to `_dispatchTurnEvent` -> `chan._emit`,
    which runs the same handlers again.

Contract pinned here:
  A `chan._emit` keeps a per-channel set of delivered frame ids and DROPS a
    repeat — the frame's own id is the identity across both paths;
  B an id-LESS frame is still delivered (it carries no identity to compare, and
    dropping it would lose the event);
  C the replay buffer still works: a buffered frame is delivered ONCE when
    flushed, and the flush cannot re-deliver an id already seen;
  D both tool paths remain subscribed (the fix is dedupe, never dropping a path);
  E node --check passes on the module.
"""
import os
import re
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FEED = os.path.join(REPO, "webui", "assets", "app", "15-feed.js")
SLASH = os.path.join(REPO, "webui", "assets", "app", "08-slash-send.js")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


SRC = open(FEED, encoding="utf-8").read()

# ---- A. the dedupe set exists and _emit consults it -------------------------
check("A1 the channel keeps a delivered-id set",
      re.search(r"_lrSeenIds:\s*Object\.create\(null\)", SRC) is not None)
check("A2 _emit reads the id and drops a repeat before running handlers",
      re.search(r"if \(chan\._lrSeenIds\[fid\]\) return;\s*\n\s*chan\._lrSeenIds\[fid\] = 1;",
                SRC) is not None)
BODY = SRC[SRC.index("_emit(kind, data, id) {"):]
BODY = BODY[:BODY.index("_flushReplay")]
def _pos(needle):
    i = BODY.find(needle)
    return i if i >= 0 else len(BODY) + 1   # absent sorts LAST: every order check fails
check("A3 the handlers run ONLY after the dedupe gate",
      _pos("_lrSeenIds[fid]") < _pos("handlers[kind]"), "order")
check("A4 the dedupe happens AFTER the replay buffer branch (a buffer is not a delivery)",
      _pos("_lrReplaying") < _pos("_lrSeenIds[fid]"), "order")

# ---- B. an id-less frame is never dropped ----------------------------------
check("B1 the gate is conditional on a non-empty id",
      re.search(r"if \(fid\) \{", BODY) is not None)
check("B2 an empty id still reaches the handlers",
      # 2026-12-13: the dedup key is kind + id (the terminal `done` projection
      # shares its frame's id) — id-less frames still bypass the gate.
      re.search(r"const fid = id \? \(kind \+ \":\" \+ String\(id\)\) : \"\";", BODY) is not None)

# ---- C. the replay still delivers once --------------------------------------
check("C1 _flushReplay re-enters _emit with the buffered id",
      re.search(r"buf\.forEach\(x => chan\._emit\(x\.kind, x\.data, x\.id\)\)", SRC)
      is not None)

# ---- D. BOTH tool paths are still subscribed (dedupe, not amputation) ------
check("D1 the per-turn stream still listens to tool.call",
      re.search(r'es\.addEventListener\("tool\.call"', open(SLASH, encoding="utf-8").read())
      is not None)
check("D2 the page feed still carries tool.call in _TURN_FEED_KINDS",
      "tool.call" in SRC[SRC.index("const _TURN_FEED_KINDS"):][:900])

# ---- E. the module still parses --------------------------------------------
try:
    r = subprocess.run(["node", "--check", FEED], capture_output=True, text=True)
    check("E1 15-feed.js parses", r.returncode == 0, (r.stderr or "")[:300])
except FileNotFoundError:
    print("SKIP node --check (node not installed)")

failed = [i for i, ok in enumerate(RESULTS) if not ok]
print("\n%d/%d checks passed" % (len(RESULTS) - len(failed), len(RESULTS)))
sys.exit(1 if failed else 0)
