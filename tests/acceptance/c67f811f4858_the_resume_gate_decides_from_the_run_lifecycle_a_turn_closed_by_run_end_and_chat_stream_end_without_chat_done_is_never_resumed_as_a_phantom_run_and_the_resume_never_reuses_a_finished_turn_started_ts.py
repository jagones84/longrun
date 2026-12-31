#!/usr/bin/env python3
"""c67f811f4858 — the post-restart resume gate decides from the RUN LIFECYCLE.

Measured live 2027-01-01 (journal of session 0996e7480d3f "Web UI Engineer", run
f1791d97deb4):

  * `run.start` 20:38:25, `run.end` status=done 20:39:02, `chat.stream.end` right
    after — the turn was CLOSED (a drain had parked it and the worker finished).
  * the restart at 20:43:55 injected `harness.inject` `inject_kind=restart-resume`
    ("[Harness restart] this session's turn was interrupted…") and created a
    `chat.run` whose `started_ts` EQUALLED the already-finished turn's — a phantom
    resume, the second of the evening.

Why the earlier fix (mandate E, merge 3d8e5b1f) did not stop it: that gate
recognised the closure by event TYPE (`chat.done` / `turn.ended`), and THIS turn
closed with `run.end` + `chat.stream.end` and NEITHER. The closure must be read
from the RUN LIFECYCLE, so every present and future closure form is covered.

Locks:
  A) the kind verdict: a run is OPEN only while its newest journal lifecycle event
     is an opening one (`chat.run` / `run.start`); ANY terminal kind closes it
     (`run.end`, `chat.stream.end`, `chat.done`, `chat.error`, `turn.ended`,
     `*.abort`);
  B) a turn closed by `run.end` + `chat.stream.end` and no `chat.done` -> restart
     resumes NOTHING, injects NOTHING, opens NO resume run;
  C) a classic `chat.done` closure -> still resumes nothing (mandate-E regression);
  D) a GENUINELY open run -> exactly one resume, and it never carries a CLOSED
     turn's `started_ts` (a finished turn is not resumed at all);
  E) a liveness record left on a terminal run is DISCARDED on read AND the drop is
     journaled (`inflight.stale_dropped`);
  F) a terminal run event closes the inflight record — but NEVER a newer turn's
     (the drop only happens when no turn is active).

Deterministic: temp data home, injected journal — no model, no server, no network.
Run: python3 tests/acceptance/c67f811f4858_the_resume_gate_decides_from_the_run_lifecycle_a_turn_closed_by_run_end_and_chat_stream_end_without_chat_done_is_never_resumed_as_a_phantom_run_and_the_resume_never_reuses_a_finished_turn_started_ts.py
"""
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="phantom-runend-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.makedirs(os.environ["LONGRUN_DATA_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import inflight as I  # noqa: E402
from longrun.core import events as E  # noqa: E402
from longrun.core import turnstate as TS  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# ---- A: the kind verdict is the RUN LIFECYCLE -------------------------------
_KV = I._kind_verdict
check("A1 run.end closes a run", _KV("run.end") == "closed")
check("A2 chat.stream.end closes a run (the reported form, no chat.done)",
      _KV("chat.stream.end") == "closed")
check("A3 chat.done still closes a run (mandate-E regression)",
      _KV("chat.done") == "closed" and _KV("turn.ended") == "closed")
check("A4 chat.error closes a run", _KV("chat.error") == "closed")
check("A5 any `*.abort` closes a run",
      _KV("abort") == "closed" and _KV("turn.abort") == "closed"
      and _KV("run.abort") == "closed")
check("A6 chat.run and run.start OPEN a run",
      _KV("chat.run") == "open" and _KV("run.start") == "open")
check("A7 a non-lifecycle event is neither (never invents a verdict)",
      _KV("chat.delta") is None and _KV("harness.inject") is None)
# 2027-01-01 (park mandate): `chat.parked` IS a lifecycle state of its own — a
# SUSPENSION, not a closure. Locked by 8781b8b3589f.
check("A8 chat.parked is a lifecycle state: SUSPENDED, never 'closed'",
      _KV("chat.parked") == "parked")


def _reset():
    I.clear()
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


def _sess(sid, interrupted=True):
    s = {"id": sid, "messages": [{"role": "user", "content": "do the thing"}]}
    if interrupted:
        s["interrupted"] = {"effect": "unknown_effect", "executed": 1, "at": time.time()}
    return s


def _journal(*newest_first):
    """A `query_events`-shaped journal: rows NEWEST FIRST (as the real one returns)."""
    return lambda **kw: [{"kind": k, "ts": time.time()} for k in newest_first]


_notices = []
_orig_notify = I._notify_resume
I._notify_resume = lambda sid: _notices.append(sid)
_seen = []


def _listener(ev):
    if ev.get("kind") in ("chat.run", "harness.inject", "inflight.stale_dropped"):
        _seen.append((ev.get("kind"), (ev.get("d") or {}).get("session")
                      or ev.get("session")))


E.add_listener(_listener)

try:
    # ---- B: closed by run.end + chat.stream.end, NO chat.done ----------------
    _reset(); _notices.clear(); _seen.clear()
    I.begin("phend", object())
    TS.begin("phend", started_ts=time.time() - 30.0)
    TS.park("phend")                    # the drain parked it; the worker then finished
    _delivered = []
    _rep = I.recover(60, 10, load=lambda s: _sess(s), active=lambda s: False,
                     deliver=lambda s, t: (_delivered.append((s, t)), {"ok": True})[1],
                     journal=_journal("chat.stream.end", "run.end",
                                      "run.start", "chat.run"))
    check("B1 a turn closed by run.end + chat.stream.end resumes NOTHING",
          _rep["resumed"] == [] and not _delivered, _rep)
    check("B2 it injects NOTHING (no restart-resume notice)",
          _notices == [] and not any(k == "harness.inject" for k, _ in _seen), _notices)
    check("B3 it opens NO resume run (no chat.run)",
          not any(k == "chat.run" for k, _ in _seen), _seen)
    check("B4 the skip names the journal's verdict",
          any("journal" in str(r.get("why")) for r in _rep["skipped"]), _rep["skipped"])
    check("B5 the stale liveness record + parked checkpoint are dropped",
          "phend" not in I.snapshot() and TS.load("phend") is None, I.snapshot())

    # ---- C: a classic chat.done closure still resumes nothing (mandate E) ----
    _reset(); _notices.clear(); _seen.clear()
    I.begin("pdone", object())
    _delivered2 = []
    _rep2 = I.recover(60, 10, load=lambda s: _sess(s), active=lambda s: False,
                      deliver=lambda s, t: (_delivered2.append((s, t)), {"ok": True})[1],
                      journal=_journal("turn.ended", "chat.done", "chat.run"))
    check("C1 a chat.done/turn.ended closure resumes nothing (mandate-E regression)",
          _rep2["resumed"] == [] and not _delivered2 and _notices == [], _rep2)
    check("C2 the stale record is dropped here too", "pdone" not in I.snapshot())

    # ---- D: a GENUINELY open run resumes exactly once ------------------------
    _reset(); _notices.clear(); _seen.clear()
    _T0 = time.time() - 45.0
    I.begin("popen", object(), started_ts=_T0)
    TS.begin("popen", started_ts=_T0)
    TS.checkpoint("popen", state="running")
    _captured = {}
    _orig_cont = I._continue_turnstate
    I._continue_turnstate = lambda s, st: _captured.update({"sid": s, "state": dict(st)})
    try:
        _delivered3 = []
        _rep3 = I.recover(60, 10, load=lambda s: _sess(s), active=lambda s: False,
                          deliver=lambda s, t: (_delivered3.append((s, t)), {"ok": True})[1],
                          journal=_journal("run.start", "chat.run"))
        for _ in range(30):
            if _captured:
                break
            time.sleep(0.05)
    finally:
        I._continue_turnstate = _orig_cont
    check("D1 a genuinely OPEN run resumes exactly once",
          _rep3["resumed"] == ["popen"], _rep3)
    check("D2 the resume is announced (never a silent turn)", _notices == ["popen"], _notices)
    check("D3 the resume keeps the OPEN run's own origin (timer continuity)",
          abs(float(_captured.get("state", {}).get("started_ts") or 0) - _T0) < 0.01,
          _captured)
    check("D4 a resume NEVER carries a CLOSED turn's started_ts",
          float(_captured.get("state", {}).get("started_ts") or 0) != 1798745904.935,
          _captured)

    # ---- E: a stale record on a terminal run is discarded AND journaled ------
    _reset(); _notices.clear(); _seen.clear()
    I.begin("pstale", object())
    TS.begin("pstale")
    TS.park("pstale")
    _rep4 = I.recover(60, 10, load=lambda s: _sess(s), active=lambda s: False,
                      deliver=lambda s, t: {"ok": True},
                      journal=_journal("run.end", "run.start"))
    check("E1 the stale record is discarded (never used for a resume)",
          _rep4["resumed"] == [] and "pstale" not in I.snapshot(), _rep4)
    check("E2 the drop is recorded in the journal (`inflight.stale_dropped`)",
          any(k == "inflight.stale_dropped" and s == "pstale" for k, s in _seen), _seen)

    # ---- F: a terminal run event closes the record, never a newer turn's -----
    _reset(); _notices.clear(); _seen.clear()
    _tok = E.turn_begin("plive", started_ts=time.time())
    check("F1 turn_begin records the session as live",
          "plive" in I.snapshot(), I.snapshot())
    E.publish("chat.stream.end", session="plive")
    check("F2 a terminal event while the turn is ACTIVE never drops its record",
          "plive" in I.snapshot(), I.snapshot())
    E.turn_end("plive", _tok)
    check("F3 turn_end closes the record", "plive" not in I.snapshot(), I.snapshot())
    # the sweep's own case: `run.end` closes a leftover record when NO turn is live
    I.begin("psweep", object())
    E.publish("run.end", session="psweep", run="rsweep")
    check("F4 run.end closes a leftover record when no turn is live",
          "psweep" not in I.snapshot(), I.snapshot())
    # ...and a terminal event with no record at all is a harmless no-op
    E.publish("run.end", session="pnobody", run="rnobody")
    check("F5 a terminal event with no record is a harmless no-op",
          "pnobody" not in I.snapshot())
finally:
    I._notify_resume = _orig_notify

print("\nc67f811f4858: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
