#!/usr/bin/env python3
"""8781b8b3589f — a PARK is a SUSPENSION, not a closure.

Measured 2026-12-31 23:26 (production journals): the restart at 23:26:14 left two
resident sessions hung FOREVER.
  * `architect`: parked at 23:25:57 after `sessions.wait` ("peer is still working")
    on A43. A43 FINISHED at 23:27:55 (final `chat.done` + `turn.ended`). Nobody ever
    woke the architect.
  * `telegram`: the parent turn parked in the same window and never restarted.
Both got `inflight.stale_dropped` with `verdict_kind=chat.stream.end` at boot.

Cause: the lifecycle verdict read the PARK's own stream bracket (`chat.parked` →
`run.end` → `chat.stream.end`, all the SAME `turn_id`) as a closure, so the parked
turn was stale-dropped before `_continue_turnstate` could continue it. And the wait
registry (`util.delivery._SENDS`) lived only in the process, so even a continued
turn re-read a `message_id` nobody knew ("no pending session message").

Locked here:
  A) the verdict is PER-TURN and PARK-AWARE: `chat.parked` ⇒ 'parked'; the park's
     `run.end`/`chat.stream.end` bracket is not a closure; a genuine closure AFTER
     the park still closes it; a newer turn's events never re-close an older turn;
  B) a parked turn (a `sessions.wait` park and a drain park) is CONTINUED at boot
     with ZERO `inflight.stale_dropped` and ZERO phantom resume;
  C) a FINISHED turn is still never resumed (the two earlier resume mandates);
  D) the wait token OUTLIVES the process: the registry is on disk, a post-restart
     `wait_on` resolves the peer's DURABLE state and returns AT ONCE when the peer
     is already terminal; `delivery.resume()` re-arms the completion watcher.

Deterministic: temp data home, injected journal, stubbed peer job — no model, no
network, no server.
Run: python3 tests/acceptance/8781b8b3589f_a_parked_turn_is_a_suspension_not_a_closure_it_survives_a_restart_is_continued_is_never_stale_dropped_and_its_wait_re_arms.py
"""
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="parkfix-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_MESSAGES_DIR"] = os.path.join(TMP, "messages")
for _k in ("data", "sessions", "cfg", "messages"):
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import inflight as I  # noqa: E402
from longrun.core import events as E  # noqa: E402
from longrun.core import turnstate as TS  # noqa: E402
from longrun.util import delivery as D  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _j(*kinds_newest_first):
    """Journal rows NEWEST FIRST, one shared turn_id (a chat turn is one turn)."""
    now = time.time()
    return lambda **kw: [{"kind": k, "ts": now - i, "turn_id": "T1"}
                         for i, k in enumerate(kinds_newest_first)]


def _j2(rows):
    return lambda **kw: rows


_notices = []
_orig_notify = I._notify_resume
I._notify_resume = lambda sid: _notices.append(sid)
_seen = []
E.add_listener(lambda ev: _seen.append((ev.get("kind"), ev.get("session"))))


def _reset():
    I.clear()
    _notices.clear()
    _seen.clear()
    for p in (I.STOP_MARK, I.RESUMED):
        try:
            os.remove(p)
        except OSError:
            pass
    try:
        for fn in os.listdir(TS._DIR):
            if fn.endswith(".json"):
                os.remove(os.path.join(TS._DIR, fn))
    except OSError:
        pass


try:
    # ---- A: the verdict is per-turn and PARK-AWARE ---------------------------
    _KV = I._kind_verdict
    check("A1 chat.parked is its own verdict ('parked')", _KV("chat.parked") == "parked")
    _v, _k, _t = I._journal_verdict("sA", query=_j(
        "chat.stream.end", "run.end", "chat.parked", "run.start", "chat.run"))
    check("A2 a park + its own stream bracket is a SUSPENSION, not a closure",
          _v == "parked", (_v, _k))
    _v2, _k2, _ = I._journal_verdict("sA", query=_j(
        "turn.ended", "chat.done", "chat.stream.end", "run.end", "chat.parked",
        "run.start", "chat.run"))
    check("A3 a GENUINE closure after the park still closes the turn",
          _v2 == "closed" and _k2 == "turn.ended", (_v2, _k2))
    _v3, _k3, _ = I._journal_verdict("sA", query=_j(
        "chat.stream.end", "run.end", "run.start", "chat.run"))
    check("A4 the phantom case (run.end + chat.stream.end, no park) is still CLOSED",
          _v3 == "closed", (_v3, _k3))
    # a NEWER, finished turn must never be re-closed/re-opened by an older park
    _v4, _k4, _ = I._journal_verdict("sA", query=_j2([
        {"kind": "turn.ended", "ts": 40, "turn_id": "T2"},
        {"kind": "chat.done", "ts": 39, "turn_id": "T2"},
        {"kind": "chat.run", "ts": 38, "turn_id": "T2"},
        {"kind": "chat.stream.end", "ts": 30, "turn_id": "T1"},
        {"kind": "run.end", "ts": 29, "turn_id": "T1"},
        {"kind": "chat.parked", "ts": 28, "turn_id": "T1"},
        {"kind": "chat.run", "ts": 27, "turn_id": "T1"}]))
    check("A5 the verdict is PER TURN: the newer turn decides", _v4 == "closed"
          and _k4 == "turn.ended", (_v4, _k4))

    # ---- B/D: a parked turn is CONTINUED, never stale-dropped ----------------
    def _recover(sid, journal, deliver=None):
        return I.recover(60, 10, load=lambda s: {"id": s, "messages": [
            {"role": "user", "content": "wait for the peer"}]},
            active=lambda s: False,
            deliver=deliver or (lambda s, t: {"ok": True}),
            journal=journal)

    def _parked(sid):
        I.begin(sid, object(), started_ts=time.time() - 30.0)
        TS.begin(sid, started_ts=time.time() - 30.0)
        TS.checkpoint(sid, state="parked")

    _reset()
    _parked("wpark")
    _cap = {}
    _oc = I._continue_turnstate
    I._continue_turnstate = lambda s, st: _cap.update({"sid": s, "state": dict(st)})
    try:
        _r = _recover("wpark", _j("chat.stream.end", "run.end", "chat.parked",
                                  "run.start", "chat.run"))
        for _ in range(30):
            if _cap:
                break
            time.sleep(0.05)
    finally:
        I._continue_turnstate = _oc
    check("B1 a turn PARKED on sessions.wait + restart is CONTINUED",
          _r["resumed"] == ["wpark"] and _cap.get("sid") == "wpark", _r)
    check("B2 it is NEVER stale-dropped",
          not any(k == "inflight.stale_dropped" for k, _s in _seen), _seen)
    check("B3 the continuation carries the parked checkpoint (state=parked)",
          _cap.get("state", {}).get("state") == "parked", _cap)
    check("B4 the continuation is announced (the operator sees it)",
          _notices == ["wpark"], _notices)

    # ---- (d) a DRAIN park survives too ---------------------------------------
    _reset()
    _parked("wdrain")
    I.note_stop("signal:15")            # a SIGTERM drain, seconds ago
    _cap2 = {}
    _oc2 = I._continue_turnstate
    I._continue_turnstate = lambda s, st: _cap2.update({"sid": s})
    try:
        _r2 = _recover("wdrain", _j("chat.stream.end", "run.end", "chat.parked"))
        for _ in range(30):
            if _cap2:
                break
            time.sleep(0.05)
    finally:
        I._continue_turnstate = _oc2
    check("P1 a DRAIN park + restart is continued (a fresh drain is not a stop)",
          _r2["resumed"] == ["wdrain"] and _cap2.get("sid") == "wdrain", _r2)

    # ---- C: regression — a FINISHED turn still resumes nothing ---------------
    _reset()
    I.begin("wdone", object())
    TS.begin("wdone")
    _r3 = _recover("wdone", _j("turn.ended", "chat.done", "run.end",
                               "chat.stream.end", "chat.run"))
    check("C1 a FINISHED turn (chat.done/turn.ended) + restart resumes NOTHING",
          _r3["resumed"] == [], _r3)
    check("C2 ...and its stale evidence is dropped, as before",
          any(k == "inflight.stale_dropped" for k, s in _seen if s == "wdone"), _seen)

    # ---- D: the wait token OUTLIVES the process ------------------------------
    _saved = dict(D.SENDS)
    _orig_job = None
    try:
        from longrun.orbit import api as _orbit
        _orig_job = _orbit.job_status
        from longrun.memory import stores as _S
        _S.save_session({"id": "peerP", "messages": [
            {"role": "user", "content": "do it"},
            {"role": "assistant", "content": "done: the peer reply"}]})
        _orbit.job_status = lambda _j: {"state": "done", "ended": time.time()}
        D.SENDS.clear()
        D._register({"message_id": "peerP:1:ab", "session": "peerP",
                     "from_session": "wpark", "mode": "turn", "job": "j1",
                     "before_messages": 0, "created": time.time()})
        check("D1 the registry is DURABLE (written to disk)",
              os.path.exists(D._SENDS_PATH) and "peerP:1:ab" in (
                  __import__("json").load(open(D._SENDS_PATH)) or {}))
        D.SENDS.clear()                     # the restart: process memory is gone
        _res = D.wait_on("peerP:1:ab", 5)
        check("D2 after a restart the wait RESOLVES and returns AT ONCE when the "
              "peer is already terminal",
              _res.get("state") == "done" and "peer reply" in str(_res.get("reply")),
              _res)
        D.SENDS.clear()
        D._register({"message_id": "peerP:2:cd", "session": "peerP",
                     "from_session": "wpark", "mode": "turn", "job": "j2",
                     "state": "running", "before_messages": 0,
                     "created": time.time()})
        D.SENDS.clear()                     # the restart again
        _armed = []
        _oreg = D._start_watcher
        D._start_watcher = lambda mid: (_armed.append(mid), True)[1]
        try:
            D.resume()
        finally:
            D._start_watcher = _oreg
        check("D3 delivery.resume() re-loads the registry AND re-arms the watcher",
              "peerP:2:cd" in D.SENDS and _armed == ["peerP:2:cd"], (_armed, list(D.SENDS)))
    finally:
        if _orig_job is not None:
            from longrun.orbit import api as _orbit2
            _orbit2.job_status = _orig_job
        D.SENDS.clear()
        D.SENDS.update(_saved)
finally:
    I._notify_resume = _orig_notify

print("\n8781b8b3589f: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
