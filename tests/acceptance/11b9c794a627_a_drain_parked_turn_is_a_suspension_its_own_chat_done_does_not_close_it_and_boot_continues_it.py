#!/usr/bin/env python3
"""11b9c794a627 — a DRAIN-PARKED turn is a SUSPENSION: its own `chat.done`
does not close it, and the boot continues it.

Measured live 2027-01-01 07:15 (proof session c831a068df5a, a 20-step task):
the `systemctl restart` drain parked the turn at step 5 — the journal shows
`chat.parked {iters: 5, steps: 5}` — and the SYNC chat worker's bracket then
published `chat.done` and finished the run `run.end {status: "done"}`. The
journal verdict walks a turn's rows oldest-first: the park set the state to
parked, `chat.done` (NOT a park-bracket kind) flipped it to CLOSED, and the
boot discarded the parked turn as "turn already closed in the journal
(run.end)" — checkpoint stale-dropped, work stopped at 5/20 lines, no error,
no resume. The park mandate (8781b8b3589f) had covered the STREAM bracket
(`run.end`/`chat.stream.end` after a park); the sync path's `chat.done`
(turn_end's `publish_done` default) and the continuation path's own
`turn_end` were never given the same rule.

Locked here:
  V) the verdict: a park followed by its own bracket — `chat.done` included —
     stays PARKED; a genuine completion after a resume (an intervening
     `chat.run`) still reads CLOSED;
  R) `recover()` CONTINUES a drain-parked turn whose journal carries the
     full park bracket (chat.parked → chat.done → run.end): resumed, never
     stale-dropped;
  T) `_continue_turnstate` on a turn that parks AGAIN publishes neither
     `chat.done` nor `chat.error` — the suspension stays a suspension.

The sync worker's own bracket (no `chat.done` for the park stub, the run
trace finishing "parked") is covered by the LIVE restart proof on the real
service — a fresh multi-step turn, `systemctl restart` mid-turn, the turn
resumed and completed — not by a source-shape assert here (pin doctrine:
behavioural pins; the HTTP surface is proven live).

Deterministic: temp data home, injected journal, stubbed chat_once —
no model, no network, no server.
Run: python3 tests/acceptance/11b9c794a627_a_drain_parked_turn_is_a_suspension_its_own_chat_done_does_not_close_it_and_boot_continues_it.py
"""
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="parkbracket-")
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

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _rows(*kinds_newest_first):
    now = time.time()
    return [{"kind": k, "ts": now - i, "turn_id": "T1"}
            for i, k in enumerate(kinds_newest_first)]


def _j(rows):
    return lambda **kw: rows


_seen = []
E.add_listener(lambda ev: _seen.append((ev.get("kind"), ev.get("session"))))
_notices = []
_orig_notify = I._notify_resume
I._notify_resume = lambda sid: _notices.append(sid)  # noqa: E731

try:
    # ---- V: the verdict -----------------------------------------------------
    _v, _k, _t = I._journal_verdict("sV", query=_j(_rows(
        "run.end", "chat.done", "chat.parked", "run.start", "chat.run")))
    check("V1 a park + its own chat.done/run.end bracket is a SUSPENSION",
          _v == "parked", (_v, _k))
    _v2, _k2, _ = I._journal_verdict("sV", query=_j(_rows(
        "chat.done", "chat.run", "run.end", "chat.done", "chat.parked",
        "chat.run")))
    check("V2 a completion AFTER a resume (intervening chat.run) still closes",
          _v2 == "closed" and _k2 == "chat.done", (_v2, _k2))

    # ---- R: recover() continues the drain-parked turn -----------------------
    _cont = {}
    _orig_cont = I._continue_turnstate
    I._continue_turnstate = lambda s, st: _cont.update(  # noqa: E731
        {"sid": s, "state": dict(st or {})})
    try:
        I.begin("drainpark", object(), started_ts=time.time() - 30.0)
        TS.begin("drainpark", started_ts=time.time() - 30.0)
        TS.park("drainpark")
        _r = I.recover(60, 10,
                       load=lambda s: {"id": s, "messages": [
                           {"role": "user", "content": "keep working"}]},
                       active=lambda s: False,
                       deliver=lambda s, t: {"ok": True},
                       journal=_j(_rows("run.end", "chat.done", "chat.parked",
                                        "run.start", "chat.run")))
        for _ in range(40):
            if _cont:
                break
            time.sleep(0.05)
    finally:
        I._continue_turnstate = _orig_cont
    check("R1 the drain-parked turn is CONTINUED at boot",
          _r["resumed"] == ["drainpark"] and _cont.get("sid") == "drainpark", _r)
    check("R2 it is NEVER stale-dropped",
          not any(k == "inflight.stale_dropped" for k, s in _seen
                  if s == "drainpark"), _seen)

    # ---- T: a continuation that parks again publishes no terminal frame -----
    from longrun.memory import stores as _S
    from longrun.agent import agent as _AG
    _S.save_session({"id": "repark", "messages": [
        {"role": "user", "content": "keep working"}]})
    TS.begin("repark", started_ts=time.time() - 60.0)
    TS.park("repark")
    _orig_once = _AG.chat_once
    _AG.chat_once = lambda sess, msg, **kw: (  # noqa: E731
        {"role": "assistant", "content": "",
         "meta": {"parked_by_shutdown": True, "reason": "service_restart",
                  "model": "m"}}, "m")
    _seen.clear()
    try:
        I._continue_turnstate("repark", TS.load("repark"))
    finally:
        _AG.chat_once = _orig_once
    _kinds = [k for k, s in _seen if s == "repark"]
    check("T1 the re-parked continuation published NO chat.done",
          "chat.done" not in _kinds, _kinds)
    check("T2 ...and NO chat.error (a park is not a failure)",
          "chat.error" not in _kinds, _kinds)
    check("T3 its checkpoint survives, still parked",
          (TS.load("repark") or {}).get("state") == "parked", TS.load("repark"))

finally:
    I._notify_resume = _orig_notify

print("\n11b9c794a627: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
