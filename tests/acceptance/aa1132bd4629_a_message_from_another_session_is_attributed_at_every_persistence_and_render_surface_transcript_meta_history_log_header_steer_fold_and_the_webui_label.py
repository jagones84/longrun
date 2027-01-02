#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a peer message is attributed everywhere it is persisted.) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""aa1132bd4629 — a peer message is attributed everywhere it is persisted.

The operator reported sessions where a message he never typed rendered as his
own ("YOU"): it came from ANOTHER session. The JSON transcript carried the
origin, but the lossless history log, the steer fold and the live WebUI label
did not always name the sender.

This pin proves the ONE derivation (`inbox.deliver` turns `from_session` into a
`{"type","id"}` sender) rides every surface:

  A the steer path — `push_steer(sender=)` records it and `live_steers` returns
    it; `adopt_live_steers` folds it into the transcript meta.
  B the lossless log — the header carries the sender; the operator's own line
    has none; an OLD-format line still parses (backward compatible).
  C the turn path — `deliver(from_session=)` forwards the sender to the
    dispatched turn (patched `orbit.api.dispatch_message`).
  D the WebUI — the live `chat.steer` handler passes the sender to `who(...)`.

Deterministic: temp stores, no server, no model, no network.
Run: python3 tests/acceptance/aa1132bd4629_a_message_..._webui_label.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-attr-")
for key, value in (
        ("LONGRUN_DATA_DIR", TMP),
        ("LONGRUN_AGENTS_FILE", os.path.join(TMP, "agents.json")),
        ("LONGRUN_JOBS_FILE", os.path.join(TMP, "jobs.json")),
        ("LONGRUN_SESSIONS_DIR", os.path.join(TMP, "sessions")),
        ("LONGRUN_GRAPH_DIR", os.path.join(TMP, "graphs")),
        ("LONGRUN_DB", os.path.join(TMP, "events.db"))):
    os.environ[key] = value
os.makedirs(os.path.join(TMP, "sessions"), exist_ok=True)
os.makedirs(os.path.join(TMP, "graphs"), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.memory import stores as STORES            # noqa: E402
from longrun.util import steering as STEER             # noqa: E402
from longrun.util import inbox as INBOX                # noqa: E402
from longrun.harness import recall_log                 # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


SRC = "s-src"
DST = "s-target"

# ── A · the steer path carries the sender ───────────────────────────────────
STEER.push_steer(DST, "peer steering text", sender={"type": "session", "id": SRC})
_steers = STEER.live_steers(DST)
check("A1 push_steer records the sender dict on the live steer",
      bool(_steers) and (_steers[0].get("sender") or {}).get("id") == SRC,
      _steers)
_folded = STORES.adopt_live_steers({"id": DST, "messages": []})
_fm = (_folded.get("messages") or [{}])[0]
check("A2 adopt_live_steers folds the origin into the transcript meta",
      _fm.get("sender") == SRC and _fm.get("sender_session") == SRC, _fm)

# ── B · the lossless log header names the sender ────────────────────────────
SESS = {"id": "s-peer", "messages": []}
STORES.append_message(SESS, "user", "the peer's real text",
                      meta={"sender": SRC, "sender_session": SRC})
_log = open(STORES.history_log_path("s-peer"), encoding="utf-8").read()
_ent = recall_log.entries(_log)
check("B1 the history-log header carries the sender",
      bool(_ent) and _ent[0]["sender"] == SRC, _log.splitlines()[0] if _log else "")
_own = {"id": "s-own", "messages": []}
STORES.append_message(_own, "user", "the operator's own text")
_log2 = open(STORES.history_log_path("s-own"), encoding="utf-8").read()
_ent2 = recall_log.entries(_log2)
check("B2 the operator's own line has no sender (unchanged 4-field header)",
      bool(_ent2) and _ent2[0]["sender"] == "" and _ent2[0]["session"] == "s-own",
      _log2.splitlines()[0] if _log2 else "")
_old = "=== 2026-01-01T00:00:00Z|user|message|s1 ===\nold body\n\n"
_oe = recall_log.entries(_old)
check("B3 an OLD-format header (no 5th field) still parses",
      bool(_oe) and _oe[0]["session"] == "s1" and _oe[0]["sender"] == ""
      and _oe[0]["body"] == "old body", _oe)

# ── C · the turn path forwards the sender ───────────────────────────────────
STORES.get_or_create_session("s-idle")
_captured = {}


def _fake_dispatch(session, message, model=None, mode="chat", sender=None,
                   subjob=None, sender_session=None):
    _captured.update({"session": session, "sender": sender,
                      "sender_session": sender_session, "mode": mode})
    return {"ok": True, "jobs": [], "count": 0}


from longrun.orbit import api as ORBIT_API            # noqa: E402
_orig = ORBIT_API.dispatch_message
ORBIT_API.dispatch_message = _fake_dispatch
try:
    _res = INBOX.deliver("s-idle", "peer to idle", from_session=SRC)
finally:
    ORBIT_API.dispatch_message = _orig
check("C1 deliver derives the sender from from_session and forwards it",
      _res.get("ok") and _captured.get("sender") == SRC
      and _captured.get("sender_session") == SRC and _captured.get("mode") == "chat",
      (_res, _captured))

# ── D · the WebUI live steer handler attributes the bubble ──────────────────
_feed = open(os.path.join(REPO, "webui", "assets", "app", "15-feed.js"),
             encoding="utf-8").read()
check("D1 the live chat.steer handler passes sender + sender_session to who()",
      'who("user", "🎯 steer: " + t, null, d.sender, null, null, d.sender_session)'
      in _feed.replace("\\u{1F3AF}", "🎯"))

print("")
print("%d/%d checks passed" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
