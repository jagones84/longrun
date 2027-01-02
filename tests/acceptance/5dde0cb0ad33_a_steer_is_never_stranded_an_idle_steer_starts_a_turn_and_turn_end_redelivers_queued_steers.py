#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a steer is never stranded: an idle steer starts a turn and turn end re-delivers queued steers) — pins wording/structure/call-shape in core, tools; drift reddens it with the behaviour intact
"""5dde0cb0ad33 — a steer is never stranded: an idle steer starts a turn and turn end re-delivers queued steers

WHY (measured 2026-12-09, session `architect`, live + from its log/JSON):
the operator typed three steers ("stop you and voice workers …") at 15:52/15:54/
15:55 while the turn was BLOCKED inside ONE `shell.exec` — a `for i in $(seq 1 20);
sleep 30; done` poll with `timeout_secs: 660` (11 min). They reached NOBODY:

  * the steer endpoint queued them UNCONDITIONALLY (it never started a turn), so a
    steer to an IDLE session is a black hole, and
  * the loop drains steers only at a boundary BETWEEN tool calls (`agent.drain_steer`),
    so a turn blocked in a long tool and then interrupted by Stop ends BEFORE that
    boundary — the steer (and two J151/J152 completion notices queued behind it)
    stayed in `STEER_INBOX` forever, shown in the transcript but never acted on.

Locked here:
  A. `steering.take_stranded` pops the unconsumed inbox; `drop_log_texts` drops
     exactly one durable entry per re-delivered text (no double-fold).
  B. `httpapi._redeliver_stranded_steers` delivers the stranded words as ONE fresh
     turn; it is a no-op while a turn is active, and on a FAILED delivery it
     RE-QUEUES them (never swallows the operator's words).
  C. the `/api/chat/steer` endpoint uses `inbox.deliver` (BUSY -> queue, IDLE ->
     turn) instead of queueing blindly, and still queues-as-steer when busy.
  D. both turn-end sites call `_redeliver_stranded_steers`.
  E. `tools._looks_like_wait_poll` recognises the exact 11-minute anti-pattern and
     leaves builds / plain sleeps alone; `_shell` clamps such a foreground loop.

Deterministic: imports registry/httpapi/steering/tools only. No server, model, net.
Run: python3 tests/acceptance/5dde0cb0ad33_a_steer_is_never_stranded_an_idle_steer_starts_a_turn_and_turn_end_redelivers_queued_steers.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-steer-")
for _k, _v in {
    "LONGRUN_AGENTS_FILE": TMP + "/agents.json",
    "LONGRUN_SESSIONS_DIR": TMP + "/sessions",
    "LONGRUN_GRAPH_DIR": TMP + "/graphs",
    "LONGRUN_DB": TMP + "/events.db",
    "LONGRUN_CONFIG_DIR": TMP + "/cfg",
    "LONGRUN_JOBS_FILE": TMP + "/jobs.json",
    "LONGRUN_TEAMS_FILE": TMP + "/teams.json",
}.items():
    os.environ[_k] = _v
for _d in ("sessions", "graphs", "cfg"):
    os.makedirs(os.path.join(TMP, _d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.util import steering as st          # noqa: E402
from longrun.tools import tools as T              # noqa: E402
from longrun.core import events as events_mod     # noqa: E402
from longrun.util import inbox as inbox_mod       # noqa: E402
import longrun.core.httpapi as H                   # noqa: E402


def _reset():
    # W0: the two in-memory dicts are gone; the typed durable SessionInbox is the
    # ONE store, so a reset forgets the sessions this pin uses.
    for _sid in ("s1", "s2", "s3", "s4", "s5", "s6"):
        st.forget_steers(_sid)


# ---- A. steering helpers -----------------------------------------------------
_reset()
st.push_steer("s1", "hello")
st.push_steer("s1", "hello")   # two identical steers must stay two records
check("A1 take_stranded pops the inbox and returns the texts",
      st.take_stranded("s1") == ["hello", "hello"]
      and not st.has_steer("s1"))
check("A2 the durable log is untouched by take_stranded (loss-safe)",
      len(st.live_steers("s1")) == 2)
st.drop_log_texts("s1", ["hello"])
check("A3 drop_log_texts drops ONE entry per text", len(st.live_steers("s1")) == 1)
st.drop_log_texts("s1", ["hello"])
check("A4 dropping the last text clears the log", st.live_steers("s1") == [])

# ---- B. the turn-end supervisor ---------------------------------------------
_reset()
st.push_steer("s2", "stop the workers")
_calls = []
inbox_mod.deliver = lambda sid, text, from_session=None, **k: (
    _calls.append((sid, text)) or {"ok": True, "mode": "turn"})
events_mod.turn_active = lambda sid: False
H._redeliver_stranded_steers({"id": "s2"})
check("B1 stranded steers are delivered as ONE turn",
      _calls == [("s2", "stop the workers")], _calls)
check("B2 the inbox AND the durable log are cleared after success",
      not st.has_steer("s2") and st.live_steers("s2") == [])

_reset()
st.push_steer("s3", "x")
inbox_mod.deliver = lambda sid, text, from_session=None, **k: {"ok": False, "error": "boom"}
H._redeliver_stranded_steers({"id": "s3"})
check("B3 a FAILED delivery RE-QUEUES the words (never swallowed)",
      st.has_steer("s3") is True)

_reset()
st.push_steer("s4", "y")
events_mod.turn_active = lambda sid: True
_called = []
inbox_mod.deliver = lambda sid, text, from_session=None, **k: (
    _called.append(1) or {"ok": True, "mode": "turn"})
H._redeliver_stranded_steers({"id": "s4"})
check("B4 while a turn is active it is a NO-OP (no re-dispatch, queue intact)",
      not _called and st.has_steer("s4") is True)

_reset()
events_mod.turn_active = lambda sid: False
_called2 = []
inbox_mod.deliver = lambda sid, text, from_session=None, **k: (
    _called2.append(1) or {"ok": True, "mode": "turn"})
H._redeliver_stranded_steers({"id": "s5"})
check("B5 with nothing queued it does not start a turn", not _called2)

# ---- C. the steer endpoint: idle -> deliver, busy -> queue -------------------
HTTP = open(os.path.join(REPO, "src", "longrun", "core", "httpapi.py"),
            encoding="utf-8").read()
_seg = HTTP[HTTP.find('if path == "/api/chat/steer":'):]
_seg = _seg[:_seg.find('if path == "/api/chat/abort":')]
check("C1 the steer endpoint checks whether a turn is running",
      "if not events.turn_active(sid):" in _seg)
check("C2 an IDLE steer is delivered (starts a turn) via the shared inbox rule",
      "inbox.deliver(sid, text" in _seg)
check("C3 a BUSY steer is still queued with push_steer",
      "push_steer(sid, text" in _seg)
check("C4 idle delivery is decided BEFORE the blind queueing",
      0 <= _seg.find("inbox.deliver(sid, text") < _seg.find("push_steer(sid, text"))

# ---- D. both turn-end sites re-deliver --------------------------------------
check("D1 both the stream and the sync turn-end call the supervisor",
      HTTP.count("_redeliver_stranded_steers(sess)") >= 2,
      HTTP.count("_redeliver_stranded_steers(sess)"))

# ---- E. the foreground wait-poll cap ----------------------------------------
_for = "for i in $(seq 1 20); do echo $i; sleep 30; done"
check("E1 the exact 11-minute anti-pattern is recognised",
      T._looks_like_wait_poll(_for) is True)
check("E2 a build with no sleep is untouched", T._looks_like_wait_poll("bash tests/battery.sh") is False)
check("E3 a plain short sleep is untouched", T._looks_like_wait_poll("sleep 5") is False)
check("E4 a while+sleep poll is recognised",
      T._looks_like_wait_poll("while true; do curl x && break; sleep 2; done") is True)
TOOLS_SRC = open(os.path.join(REPO, "src", "longrun", "tools", "tools.py"),
                 encoding="utf-8").read()
check("E5 _shell clamps a foreground wait/poll to the cap",
      "_WAIT_POLL_CAP_SECS" in TOOLS_SRC
      and "if _looks_like_wait_poll(command):" in TOOLS_SRC
      and 'args = dict(args, timeout_secs=_WAIT_POLL_CAP_SECS)' in TOOLS_SRC)
check("E6 the clamp teaches the background escape hatch",
      "background:true" in TOOLS_SRC and "_cap_hint" in TOOLS_SRC)

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
