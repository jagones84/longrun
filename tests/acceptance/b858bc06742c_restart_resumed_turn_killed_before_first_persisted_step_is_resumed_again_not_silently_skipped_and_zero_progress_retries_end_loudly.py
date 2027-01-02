#!/usr/bin/env python3
"""b858bc06742c — a resumed turn killed BEFORE its first persisted step is
resumed AGAIN, not silently skipped; zero-progress retries end LOUDLY.

Measured 2027-01-01 (production, session `architect`): the turn began 05:29:57,
was interrupted by the 05:54:20 restart and RESUMED at the 05:54:22 boot
(`service.resume` resumed=[architect], `harness.inject` restart-resume
05:54:23, `chat.run` 05:54:23). The next restart stopped the service at
05:54:48 — 25 s later, before the continuation persisted a single step (no
`context.built`, no `cost.usage`, no `tool.call` after the resume; the
turnstate checkpoint kept ts=1798779257.037, written 05:54:17). The resume
mark written at delivery (`inflight_resumed.json`: architect ->
1798779257.037) therefore equalled the checkpoint `ts` at EVERY later boot,
and NINE consecutive boots (05:54:51, 05:57:34, 05:57:35, 06:01:07, 06:01:46,
06:10:27, 06:13:18, 06:42:24, 06:57:58) skipped the session with "already
resumed for this interruption" while its checkpoint still said state=running
and the journal turn was still open: a silent, permanent limbo — no steps,
no error, no remains.

Cause: the idempotence mark is written at DELIVERY time, but the checkpoint
`ts` only advances at a persisted step boundary, so a pre-step kill of the
resumed turn is indistinguishable from the interruption already consumed.

Locked here:
  A) the incident's exact shape — legacy bare-ts mark == checkpoint ts, live
     checkpoint, OPEN journal turn — is RESUMED, not skipped;
  B) a delivery ADVANCES the interruption identity: the checkpoint is
     re-stamped (fresh ts, counters untouched) and the mark records the ts
     AS FOUND + the delivery generation + the counter snapshot;
  C) a second pre-step kill is a NEW interruption (ts != mark) and resumes
     again — the chain is bounded by generations, not by silence;
  D) zero-progress generations past the bound close the turn LOUDLY: the
     cannot-resume banner fires, an `inflight.resume_exhausted` event is
     published, the autodebug register is filed, the checkpoint is dropped,
     and the skip names the exhaustion;
  E) progress RESETS the generation count (a turn that keeps moving across
     restarts is resumed at every boot — runs survive restarts);
  F) regressions: ts == mark with NO live checkpoint still skips; ts == mark
     with a journal that holds NO verdict still skips (never resurrect on a
     guess); a CLOSED journal turn is still discarded, never resumed.

Deterministic: temp data home, injected journal, captured continuation —
no model, no network, no server.
Run: python3 tests/acceptance/b858bc06742c_restart_resumed_turn_killed_before_first_persisted_step_is_resumed_again_not_silently_skipped_and_zero_progress_retries_end_loudly.py
"""
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="reinterrupt-")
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


def _open_journal(**kw):
    return [{"kind": "chat.run", "ts": time.time() - 5, "turn_id": "T1"}]


def _closed_journal(**kw):
    now = time.time()
    return [{"kind": "turn.ended", "ts": now - 1, "turn_id": "T1"},
            {"kind": "chat.done", "ts": now - 2, "turn_id": "T1"},
            {"kind": "chat.run", "ts": now - 3, "turn_id": "T1"}]


def _no_journal(**kw):
    return []


_notices = []
_orig_notify = I._notify_resume
I._notify_resume = lambda sid: _notices.append(sid)  # noqa: E731
_seen = []
E.add_listener(lambda ev: _seen.append((ev.get("kind"), ev.get("session"))))
_banners = []
_orig_banner = I._write_cannot_resume
I._write_cannot_resume = lambda sess, reason: _banners.append(  # noqa: E731
    ((sess or {}).get("id"), reason))
_registered = []
try:
    from longrun.agent import agent as _AG
    _orig_register = _AG._register_autodebug_crossing
    _orig_register_pub = _AG.register_autodebug_crossing
    _capture_register = lambda *a, **kw: (  # noqa: E731
        _registered.append((a, kw)), None)[1]
    _AG._register_autodebug_crossing = _capture_register
    _AG.register_autodebug_crossing = _capture_register
except Exception:  # noqa: BLE001 — the register call is best-effort in prod too
    _AG = None
_cont = {}
_orig_cont = I._continue_turnstate
I._continue_turnstate = lambda s, st: _cont.update(  # noqa: E731
    {"sid": s, "state": dict(st or {})})


def _reset():
    I.clear()
    for p in (I.STOP_MARK, I.RESUMED):
        try:
            os.remove(p)
        except OSError:
            pass
    for _sid in list(TS.resumable()):
        TS.drop(_sid)
    _notices.clear()
    _seen.clear()
    _banners.clear()
    _registered.clear()
    _cont.clear()


def _recover(journal, zpm=3):
    return I.recover(60, 10,
                     load=lambda s: {"id": s, "messages": [
                         {"role": "user", "content": "do the work"}]},
                     active=lambda s: False,
                     deliver=lambda s, t: {"ok": True},
                     journal=journal, zero_progress_max=zpm)


def _wait_cont(sid):
    for _ in range(40):
        if _cont.get("sid") == sid:
            return True
        time.sleep(0.05)
    return False


try:
    # ---- A/B: the incident's exact shape resumes again ---------------------
    _reset()
    TS.begin("victim", iters=38, work_steps=35, total_work_steps=35,
             started_ts=time.time() - 1500)
    _T = TS.load("victim")["ts"]
    I._mark_resumed("victim", _T)      # the legacy bare-ts mark, as pre-fix code wrote it
    check("A0 a legacy bare-ts mark parses as (ts, count=1, progress unknown)",
          I._resumed_entry(I._resumed_map().get("victim")) == (_T, 1, None),
          I._resumed_map().get("victim"))
    _r = _recover(_open_journal)
    check("A1 ts == mark + LIVE checkpoint + OPEN journal turn is RESUMED, not skipped",
          _r["resumed"] == ["victim"], _r)
    check("A2 the continuation was dispatched", _wait_cont("victim"), _cont)
    _cp = TS.load("victim")
    check("B1 the delivery RE-STAMPED the checkpoint (a fresh interruption identity)",
          _cp["ts"] > _T, _cp)
    check("B2 the re-stamp left the turn counters untouched",
          (_cp["iters"], _cp["total_work_steps"]) == (38, 35), _cp)
    _e = I._resumed_entry(I._resumed_map().get("victim"))
    check("B3 the mark records the ts AS FOUND + generation 1 + the counter snapshot",
          _e[0] == _T and _e[1] == 1 and tuple(_e[2]) == (38, 35, 0), _e)
    _F = _cp["ts"]

    # ---- C: a second pre-step kill is a NEW interruption --------------------
    _cont.clear()
    _r2 = _recover(_open_journal)     # counters unmoved: the continuation died again
    _e2 = I._resumed_entry(I._resumed_map().get("victim"))
    check("C1 the re-interrupted turn resumes AGAIN (no silent skip)",
          _r2["resumed"] == ["victim"], _r2)
    check("C2 the generation advanced and the mark moved to the re-stamped ts",
          _e2[0] == _F and _e2[1] == 2, _e2)

    # ---- D: zero-progress generations are bounded — then LOUD ---------------
    _r3 = _recover(_open_journal)
    check("D0 generation 3 still resumes (the bound is not a hair trigger)",
          _r3["resumed"] == ["victim"], _r3)
    _r4 = _recover(_open_journal)
    check("D1 generation 4 (past the bound) does NOT resume",
          _r4["resumed"] == [], _r4)
    check("D2 the skip names the exhaustion",
          any("exhausted" in (s.get("why") or "") for s in _r4["skipped"]), _r4)
    check("D3 the cannot-resume banner fired for the session",
          bool(_banners) and _banners[-1][0] == "victim", _banners)
    check("D4 an inflight.resume_exhausted journal event was published",
          any(k == "inflight.resume_exhausted" for k, _s in _seen), _seen)
    check("D5 the autodebug register was filed (slug + failure mode)",
          bool(_registered)
          and _registered[-1][0][1] == "restart-resume-zero-progress"
          and _registered[-1][1].get("failure_mode") == "unaware_of_termination",
          _registered)
    check("D6 the checkpoint was dropped — no later boot re-enters the turn",
          TS.load("victim") is None)

    # ---- E: progress resets the generation count ----------------------------
    _reset()
    TS.begin("prog", iters=10, work_steps=10, total_work_steps=10,
             started_ts=time.time() - 900)
    I._mark_resumed("prog", TS.load("prog")["ts"])
    _recover(_open_journal)
    TS.checkpoint("prog", iters=11, work_steps=11, total_work_steps=11)
    _re = _recover(_open_journal)
    _ee = I._resumed_entry(I._resumed_map().get("prog"))
    check("E1 a turn that PERSISTED a step resumes with the generation reset to 1",
          _re["resumed"] == ["prog"] and _ee[1] == 1
          and tuple(_ee[2]) == (11, 11, 0), (_re, _ee))

    # ---- F: the historical skips still hold ---------------------------------
    _reset()
    I.begin("gone", object(), started_ts=time.time() - 60)
    I._mark_resumed("gone", I.snapshot()["gone"]["ts"])
    _rf1 = _recover(_open_journal)
    check("F1 ts == mark with NO live checkpoint still skips (already resumed)",
          _rf1["resumed"] == []
          and any(s.get("why") == "already resumed for this interruption"
                  for s in _rf1["skipped"]), _rf1)
    _reset()
    TS.begin("quiet", started_ts=time.time() - 60)
    I._mark_resumed("quiet", TS.load("quiet")["ts"])
    _rf2 = _recover(_no_journal)
    check("F2 ts == mark + live checkpoint + NO journal verdict still skips "
          "(never resurrect on a guess)",
          _rf2["resumed"] == []
          and any(s.get("why") == "already resumed for this interruption"
                  for s in _rf2["skipped"]), _rf2)
    _reset()
    TS.begin("done", started_ts=time.time() - 60)
    I._mark_resumed("done", TS.load("done")["ts"])
    _rf3 = _recover(_closed_journal)
    check("F3 a CLOSED journal turn is still discarded, mark or no mark",
          _rf3["resumed"] == []
          and any(k == "inflight.stale_dropped" for k, s in _seen if s == "done"),
          (_rf3, _seen))
finally:
    I._notify_resume = _orig_notify
    I._write_cannot_resume = _orig_banner
    I._continue_turnstate = _orig_cont
    if _AG is not None:
        _AG._register_autodebug_crossing = _orig_register
        _AG.register_autodebug_crossing = _orig_register_pub

print("\nb858bc06742c: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
