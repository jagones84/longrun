#!/usr/bin/env python3
"""68d006118546 — a resumed turn killed MID-ROUND after completing tools
counts as progress and is not exhausted.

Measured 2027-01-01 (production, session `telegram`, run 987be2022ff4,
turn 9a15a496c07d475a9b24c52e5bbf08d7): restarts at 14:58:35, 15:01:14,
15:02:39 and 15:05:59 UTC each resumed the turn; EVERY continuation then
executed tools (15 / 10 / 6 / 7 tool.calls, parked in `job.wait` on J19)
and the process died mid-round. At 15:07:51 boot recovery closed the turn
LOUDLY (`inflight.resume_exhausted`, generations=4) as if no continuation
had ever persisted a step — yet the journal holds dozens of completed
tool calls and tool cards per segment, and no chat.error/exception.

Cause: the zero-progress judge in `inflight._resume_turnstate` compares
only (iters, total_work_steps), and those counters reach disk ONLY at the
loop head (`agent.py` checkpoint before `iters += 1`). A round that
completes tools and is then killed while blocked in the next tool
(`job.wait`) never reaches the next loop head, so the checkpoint counters
are byte-identical at every boot and each productive continuation is
counted as a zero-progress retry. Tool completion itself
(`turnstate.clear_pending_tool`, called after EVERY tool) persisted no
counter at all.

Fix locked here: the checkpoint carries `tools_completed`, incremented by
`clear_pending_tool` (the one completion door), preserved across
`begin()` on resume, and included in the inflight progress tuple. Legacy
2-element progress marks pad with 0, so old records keep their meaning.

  A) turnstate: begin defaults tools_completed=0; clear_pending_tool
     increments it (and still clears pending_tool); checkpoint persists it.
  B) a continuation that completes tools mid-round (counters iters/total
     UNMOVED, exactly the telegram shape) resets the generation to 1.
  C) repeated mid-round kills never exhaust: resumed every boot, no banner.
  D) a TRUE zero-progress turn (no tool completes) still exhausts loudly.
  E) legacy 2-tuple progress marks pad to 3-tuples; new marks write 3.

Deterministic: temp data home, injected journal, captured continuation.
Run: python3 tests/acceptance/68d006118546_a_resumed_turn_killed_mid_round_after_completing_tools_counts_as_progress_and_is_not_exhausted.py
"""
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="midround-progress-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_MESSAGES_DIR"] = os.path.join(TMP, "messages")
for _k in ("data", "sessions", "cfg", "messages"):
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import inflight as I  # noqa: E402
from longrun.core import turnstate as TS  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _open_journal(**kw):
    return [{"kind": "chat.run", "ts": time.time() - 5, "turn_id": "T1"}]


_banners = []
_orig_banner = I._write_cannot_resume
I._write_cannot_resume = lambda sess, reason: _banners.append(  # noqa: E731
    ((sess or {}).get("id"), reason))
_orig_notify = I._notify_resume
I._notify_resume = lambda sid: None  # noqa: E731
_cont = {}
_orig_cont = I._continue_turnstate
I._continue_turnstate = lambda s, st: _cont.update(  # noqa: E731
    {"sid": s, "state": dict(st or {})})
_registered = []
try:
    from longrun.agent import agent as _AG
    _orig_register = _AG._register_autodebug_crossing
    _orig_register_pub = _AG.register_autodebug_crossing
    _capture = lambda *a, **kw: (_registered.append((a, kw)), None)[1]  # noqa: E731
    _AG._register_autodebug_crossing = _capture
    _AG.register_autodebug_crossing = _capture
except Exception:  # noqa: BLE001
    _AG = None


def _reset():
    I.clear()
    for p in (I.STOP_MARK, I.RESUMED):
        try:
            os.remove(p)
        except OSError:
            pass
    for _sid in list(TS.resumable()):
        TS.drop(_sid)
    _banners.clear()
    _registered.clear()
    _cont.clear()


def _recover():
    return I.recover(60, 10,
                     load=lambda s: {"id": s, "messages": [
                         {"role": "user", "content": "do the work"}]},
                     active=lambda s: False,
                     deliver=lambda s, t: {"ok": True},
                     journal=_open_journal, zero_progress_max=3)


def _entry(sid):
    return I._resumed_entry(I._resumed_map().get(sid))


try:
    # ---- A: the turnstate counter itself -----------------------------------
    _reset()
    TS.begin("tele", iters=10, work_steps=10, total_work_steps=10,
             started_ts=time.time() - 900)
    check("A1 begin() opens tools_completed at 0",
          TS.load("tele").get("tools_completed") == 0, TS.load("tele"))
    TS.pending_tool("tele", "shell.exec", {"command": "ls"})
    TS.clear_pending_tool("tele")
    TS.pending_tool("tele", "shell.exec", {"command": "ls"})
    TS.clear_pending_tool("tele")
    _cp = TS.load("tele")
    check("A2 clear_pending_tool increments tools_completed and clears pending",
          _cp.get("tools_completed") == 2 and _cp.get("pending_tool") is None, _cp)
    TS.clear_pending_tool("tele")  # nothing pending: spurious clear
    check("A2b a clear with nothing pending does NOT fabricate progress",
          TS.load("tele").get("tools_completed") == 2, TS.load("tele"))
    TS.checkpoint("tele", tools_completed=7)
    check("A3 checkpoint() persists tools_completed",
          TS.load("tele").get("tools_completed") == 7, TS.load("tele"))
    TS.begin("tele", iters=10, work_steps=10, total_work_steps=10,
             tools_completed=7, started_ts=time.time() - 900)
    check("A4 begin() on resume PRESERVES tools_completed (never resets it)",
          TS.load("tele").get("tools_completed") == 7, TS.load("tele"))

    # ---- B/C: the telegram shape — productive mid-round kills --------------
    _reset()
    TS.begin("tele", iters=10, work_steps=10, total_work_steps=10,
             started_ts=time.time() - 900)
    I._mark_resumed("tele", TS.load("tele")["ts"])
    _r1 = _recover()
    check("B1 first delivery resumes at generation 1 with progress (10,10,0)",
          _r1["resumed"] == ["tele"] and _entry("tele")[1] == 1
          and tuple(_entry("tele")[2]) == (10, 10, 0), (_r1, _entry("tele")))
    # The continuation completes 3 tools mid-round, then dies in job.wait:
    # iters/total_work_steps NEVER move (no loop-head checkpoint), exactly
    # the measured telegram segments.
    for _ in range(3):
        TS.pending_tool("tele", "job.wait", {"job": "J19"})
        TS.clear_pending_tool("tele")
    _r2 = _recover()
    check("B2 mid-round tool completions count as progress: generation resets to 1",
          _r2["resumed"] == ["tele"] and _entry("tele")[1] == 1
          and tuple(_entry("tele")[2]) == (10, 10, 3), (_r2, _entry("tele")))
    _survived = True
    for _round in range(4):
        TS.pending_tool("tele", "job.wait", {"job": "J19"})
        TS.clear_pending_tool("tele")
        TS.pending_tool("tele", "job.wait", {"job": "J19"})
        TS.clear_pending_tool("tele")
        _rr = _recover()
        _survived = _survived and _rr["resumed"] == ["tele"] \
            and _entry("tele")[1] == 1
    check("C1 repeated productive mid-round kills NEVER exhaust (4 more boots)",
          _survived and not _banners, (_entry("tele"), _banners))

    # ---- D: true zero progress still exhausts loudly ------------------------
    _reset()
    TS.begin("stuck", iters=5, work_steps=5, total_work_steps=5,
             started_ts=time.time() - 900)
    I._mark_resumed("stuck", TS.load("stuck")["ts"])
    _recover()
    _recover()
    _recover()
    _r4 = _recover()
    check("D1 a turn whose tools NEVER complete still exhausts at generation 4",
          _r4["resumed"] == []
          and any("exhausted" in (s.get("why") or "") for s in _r4["skipped"])
          and bool(_banners) and TS.load("stuck") is None,
          (_r4, _banners))

    # ---- E: legacy marks ----------------------------------------------------
    check("E1 a legacy 2-element progress mark pads tools_completed=0",
          I._resumed_entry({"ts": 123.0, "count": 2, "progress": [10, 10]})
          == (123.0, 2, (10, 10, 0)),
          I._resumed_entry({"ts": 123.0, "count": 2, "progress": [10, 10]}))
    _reset()
    TS.begin("leg", iters=1, work_steps=1, total_work_steps=1,
             started_ts=time.time() - 60)
    I._mark_resumed("leg", TS.load("leg")["ts"], count=1, progress=(1, 1, 0))
    check("E2 _mark_resumed writes the 3-element progress list",
          I._resumed_map().get("leg", {}).get("progress") == [1, 1, 0],
          I._resumed_map().get("leg"))
finally:
    I._notify_resume = _orig_notify
    I._write_cannot_resume = _orig_banner
    I._continue_turnstate = _orig_cont
    if _AG is not None:
        _AG._register_autodebug_crossing = _orig_register
        _AG.register_autodebug_crossing = _orig_register_pub

print("\n68d006118546: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
