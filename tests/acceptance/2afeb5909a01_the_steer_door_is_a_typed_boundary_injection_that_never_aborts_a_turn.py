#!/usr/bin/env python3
"""2afeb5909a01 — the steer door is a typed boundary injection that never aborts a turn.

WHY (orchestrator protocol W2, 2026-12-23): a steer used to INTERRUPT — the WebUI
`steerNow` unshifted the message into the client queue and POSTed `/api/chat/abort`,
so a message killed the running turn (an utterance acted as a stop). The protocol
splits the two verbs: a steer is a TYPED boundary injection (`steer_add` append,
`steer_redirect` replace-the-current-directive) applied at the next step, and it
NEVER aborts; only `POST /api/chat/abort` (the `stop` kind) may stop a turn.

Deterministic and offline: the shim is executed against an isolated inbox dir, and
the door/WebUI contracts are read as source. No model, no network, no server.

Run: python3 tests/acceptance/2afeb5909a01_the_steer_door_is_a_typed_boundary_injection_that_never_aborts_a_turn.py
"""
import io
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="longrun-v2afe-")
os.environ["LONGRUN_SESSION_INBOX_DIR"] = os.path.join(TMP, "session_inbox")
os.environ.setdefault("LONGRUN_DATA_DIR", os.path.join(TMP, "data"))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(rel):
    with io.open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


# ---- A: the shim stores the TYPED verb and drains it -------------------------
from longrun.util import steering  # noqa: E402
from longrun.util import session_inbox  # noqa: E402

SID = "w2-steer-door"
steering.push_steer(SID, "append this directive", steer_id="e-add", kind="steer_add")
steering.push_steer(SID, "replace with THIS", steer_id="e-redir", kind="steer_redirect")
kinds = [e.get("kind") for e in session_inbox.events(SID)]
check("A1 steer_add is stored as a steer_add event", "steer_add" in kinds, kinds)
check("A2 steer_redirect is stored as a steer_redirect event", "steer_redirect" in kinds, kinds)

drained = steering.drain_steer(SID)
check("A3 drain_steer returns BOTH steer kinds (append + redirect)",
      drained == ["append this directive", "replace with THIS"], drained)
check("A4 the drained events are no longer pending",
      session_inbox.pending(SID, kinds=session_inbox.STEER_KINDS) == [])

# a bad kind must never wedge a turn: it falls back to steer_add
steering.push_steer(SID, "bad kind text", steer_id="e-bad", kind="not_a_kind")
bad = [e for e in session_inbox.events(SID) if e.get("id") == "e-bad"]
check("A5 an unknown steer kind falls back to steer_add (never lost, never wedged)",
      bool(bad) and bad[0].get("kind") == "steer_add", bad)
steering.drain_steer(SID)

# ---- B: the HTTP door carries and echoes the kind ----------------------------
HTTP = _read("src/longrun/core/httpapi.py")
check("B1 the steer door reads a `kind` parameter",
      'body.get("kind") or qs.get("kind")' in HTTP)
check("B2 the door accepts exactly the two steer kinds",
      '("steer_add", "steer_redirect")' in HTTP)
check("B3 the door passes the kind to push_steer",
      "push_steer(sid, text, steer_id=steer_id, kind=_kind)" in HTTP)
check("B4 the door echoes the kind back to the caller",
      '"kind": _kind})' in HTTP)
check("B5 /api/chat/live exposes the typed inbox depth",
      '"inbox": inbox,' in HTTP and "session_inbox as _sib" in HTTP)

# ---- C: the WebUI steer posts the typed event, never an abort ----------------
TR = _read("webui/assets/app/05-transcript.js")
SEND = _read("webui/assets/app/08-slash-send.js")
VOICE = _read("webui/assets/app/07-voice.js")
FEED = _read("webui/assets/app/15-feed.js")
BOOT = _read("webui/assets/app/23-layout-boot.js")
INDEX = _read("webui/index.html")
STEERNOW = TR.split("function steerNow(m)", 1)[1].split("\n}", 1)[0]

check("C1 steerNow POSTs the typed redirect to /api/chat/steer",
      'api("POST", "/api/chat/steer"' in STEERNOW
      and 'kind: "steer_redirect"' in STEERNOW)
check("C2 steerNow NEVER posts an abort", "/api/chat/abort" not in STEERNOW)
check("C3 steerNow no longer fronts a client queue with an abort",
      "q.unshift(it)" not in STEERNOW)
check("C4 the send path still routes steer through steerNow",
      "steerNow({ raw: _rawMsg" in SEND)
check("C5 the transport failure keeps the operator's words (falls back to the queue)",
      "enqueueMsg(it)" in STEERNOW)

# every surface now promises injection, not interruption
check("C6 the queue chip promises injection, not an interrupt",
      "no interruption" in TR and "interrupt the running turn" not in TR)
check("C7 the mode button + menu promise injection",
      "never interrupted" in BOOT and "no interruption" in INDEX)
check("C8 the send-button tooltip promises injection for steer",
      "no interruption" in FEED and "interrupt the running turn and send this prompt next" not in FEED)

# the one deliberate inject-style exception stays marked
check("C9 voice talk-over stays the marked inject exception",
      "chat/steer" in VOICE and "Deliberate exception" in VOICE)

# ---- D: only the abort door may stop (source truth) --------------------------
ABORT = HTTP.split('if path == "/api/chat/abort":', 1)[1].split('if path == "/api/improve":', 1)[0]
check("D1 the abort door still fans out the hard stop",
      # 2026-12-31 (INTENT CHANGE): the Stop is now DURABLE — `mark_stopped`
      # records the session-keyed stop (survives a restart; blocks the boot
      # resume) AND pushes the in-process abort flag. The fan-out is unchanged;
      # only the writer moved from `push_abort` to the ONE durable door.
      "mark_stopped(_s, by=\"operator\", reason=\"stop_all\")" in ABORT
      and "mark_stopped(sid, by=\"operator\", reason=\"stop\")" in ABORT)

import shutil  # noqa: E402
shutil.rmtree(TMP, ignore_errors=True)
print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
