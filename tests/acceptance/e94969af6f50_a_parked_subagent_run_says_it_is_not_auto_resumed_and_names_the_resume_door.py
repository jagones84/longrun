#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a parked subagent run is AUTO-RESUMED at boot and names the resume door.) — pins wording/structure/call-shape in agent, core; drift reddens it with the behaviour intact
"""e94969af6f50 — a parked subagent run is AUTO-RESUMED at boot and names the resume door.

WHY (measured 2026-12-29): every `harness.restart` parks the in-flight subagent
runs (`termination="parked"`). The old summary promised "the work resumes after
the restart" but NOTHING re-enters a parked run after boot (only the chat-turn
goal path resumes) — three children of one session died that way and the parent
re-dispatched from scratch. The parked text and the verdict must now tell the
truth and hand over the ONE call that continues the thread.

Deterministic: source pins + a real `_verdict` call, no model, no server.
Run: python3 tests/acceptance/e94969af6f50_a_parked_subagent_run_says_it_is_not_auto_resumed_and_names_the_resume_door.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail and not ok else ""))


api = open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"), encoding="utf-8").read()
sub = open(os.path.join(REPO, "src", "longrun", "agent", "subagent.py"), encoding="utf-8").read()

check("A1 the parked summary no longer promises a resume that never happens",
      "the work resumes after the restart" not in api)
check("A2 the parked summary says the run IS re-entered at the next boot",
      "re-entered at the next boot (resume_parked)" in api)
check("A3 the parked summary also names subagent.resume",
      "subagent.resume" in api)

from longrun.agent import subagent as S  # noqa: E402
ok, err = S._verdict({"status": "done", "termination": "parked"})
check("B1 a parked result is still NOT a success", ok is False, ok)
check("B2 the verdict says the record keeps the history",
      "record keeps the history" in err, err)
check("B3 the verdict names subagent.resume", "subagent.resume" in err, err)
check("B4 the verdict still names the restart (not 'truncated')",
      "parked" in err and "truncated" not in err, err)

# ---- C: the auto-resume sweep (2026-12-29) --------------------------------
check("C1 subagent.py defines resume_parked", "def resume_parked(before=None, max_n=3, background=False" in sub)
check("C2 it scans for termination == 'parked'", '_resumable(rec)' in sub and 'rec.get("termination") == "parked"' in sub)
check("C3 it re-enters through the resume() door", '_box["res"] = resume(' in sub and "_resume_record(rec" in sub)
check("C4 it is bounded and fail-open", "max_n" in sub and "Never raises" in sub)
http = open(os.path.join(REPO, "src", "longrun", "core", "httpapi.py"), encoding="utf-8").read()
check("C5 the boot path calls resume_parked", "_sub.resume_parked(" in http)
check("C6 the boot path publishes the sweep result", 'publish("subagent.resume_parked"' in http)

# C7: the sweep on an empty dir returns the documented shape, never raises
import tempfile as _tf  # noqa: E402
_old = S.SUBAGENT_DIR
S.SUBAGENT_DIR = _tf.mkdtemp(prefix="sf-e94969-empty-")
try:
    _empty = S.resume_parked()
except Exception as _e:  # noqa: BLE001
    _empty = {"error": str(_e)}
finally:
    S.SUBAGENT_DIR = _old
check("C7 resume_parked on an empty dir returns {resumed:[], skipped:[]}",
      isinstance(_empty, dict) and _empty.get("resumed") == [] and _empty.get("skipped") == [],
      str(_empty)[:200])

# ---- D: stubbed-resume behavioural coverage (real resume_parked, stubbed resume) ----
# The sweep's branches were only source-pinned above (C1-C6) plus an empty-dir
# call (C7). These checks run the REAL resume_parked against a temp
# SUBAGENT_DIR with S.resume stubbed (no model, no spawn): each parked record
# must be re-entered exactly once through resume() with its own goal/parent/
# model/role/session/worktree, and the bounds must hold.
import json as _json  # noqa: E402
import threading as _threading  # noqa: E402
import time as _time  # noqa: E402

_calls = []
_calls_lock = _threading.Lock()
_sleep_s = [0.0]
_clear_on_resume = [False]
_stub_dir = [None]


def _stub_resume(sid, goal, parent_run_id=None, max_steps=None, model=None,
                 role=None, session=None, worktree=None, **_kw):
    with _calls_lock:
        _calls.append({"id": sid, "goal": goal, "parent": parent_run_id,
                       "max_steps": max_steps, "model": model, "role": role,
                       "session": session, "worktree": worktree})
    if _sleep_s[0]:
        _time.sleep(_sleep_s[0])
    if _clear_on_resume[0] and _stub_dir[0]:
        # Mirror the real spawn(): it overwrites the durable record with a
        # fresh `running` record (no termination) before returning.
        _p = os.path.join(_stub_dir[0], sid + ".json")
        try:
            _rec = _json.load(open(_p, encoding="utf-8"))
            _rec.pop("termination", None)
            _rec["status"] = "running"
            _json.dump(_rec, open(_p, "w", encoding="utf-8"))
        except Exception:  # noqa: BLE001
            pass
    return {"subagent_id": sid, "run_id": "run-" + sid, "goal": goal}


def _write_rec(d, sid, created=1000.0, termination="parked", goal=None):
    rec = {"id": sid, "goal": goal or ("goal-" + sid),
           "termination": termination, "status": "done", "created": created,
           "parent": "parent-1", "model": "m1", "role": "worker",
           "session": "sess-1", "worktree": None, "max_steps": 7}
    with open(os.path.join(d, sid + ".json"), "w", encoding="utf-8") as f:
        _json.dump(rec, f)
    return rec


def _reset_calls():
    with _calls_lock:
        _calls.clear()
    _sleep_s[0] = 0.0
    _clear_on_resume[0] = False


_old_resume = S.resume
_old_dir2 = S.SUBAGENT_DIR
try:
    S.resume = _stub_resume

    # (a) a single parked record is resumed once, with its own fields
    _d = _tf.mkdtemp(prefix="sf-e94969-a-")
    S.SUBAGENT_DIR = _d
    _stub_dir[0] = _d
    _write_rec(_d, "sub_a", created=1000.0)
    _reset_calls()
    _r = S.resume_parked()
    check("D1a single parked record is resumed", _r.get("resumed") == [{"id": "sub_a", "run_id": "run-sub_a"}], str(_r)[:300])
    check("D1b resume() called once with the record's goal/parent/model/role/session",
          len(_calls) == 1 and _calls[0]["id"] == "sub_a" and _calls[0]["goal"] == "goal-sub_a"
          and _calls[0]["parent"] == "parent-1" and _calls[0]["model"] == "m1"
          and _calls[0]["role"] == "worker" and _calls[0]["session"] == "sess-1"
          and _calls[0]["max_steps"] == 7, str(_calls)[:300])

    # (b) max_n=1 bounds the sweep to one resume out of three parked records
    _d = _tf.mkdtemp(prefix="sf-e94969-b-")
    S.SUBAGENT_DIR = _d
    _stub_dir[0] = _d
    for _sid in ("sub_b1", "sub_b2", "sub_b3"):
        _write_rec(_d, _sid, created=1000.0)
    _reset_calls()
    _r = S.resume_parked(max_n=1)
    check("D2 max_n=1 resumes exactly one of three parked records",
          len(_r.get("resumed") or []) == 1 and len(_calls) == 1, str(_r)[:300] + " calls=" + str(_calls)[:200])

    # (c) max_n=0 disables the sweep entirely (explicit 0, not `or`)
    _reset_calls()
    _r = S.resume_parked(max_n=0)
    check("D3 max_n=0 disables the sweep (no resume calls, empty result)",
          _r.get("resumed") == [] and _r.get("skipped") == [] and _calls == [], str(_r)[:200])

    # (d) `before` bound: only records created before the cut are resumed
    _d = _tf.mkdtemp(prefix="sf-e94969-d-")
    S.SUBAGENT_DIR = _d
    _stub_dir[0] = _d
    _write_rec(_d, "sub_old", created=1000.0)
    _write_rec(_d, "sub_new", created=2000.0)
    _reset_calls()
    _r = S.resume_parked(before=1500.0)
    check("D4 before= bound resumes only records created before the cut",
          [x["id"] for x in (_r.get("resumed") or [])] == ["sub_old"] and [c["id"] for c in _calls] == ["sub_old"],
          str(_r)[:300] + " calls=" + str(_calls)[:200])

    # (e) duplicate avoidance: once resumed (record overwritten to `running`,
    # as the real spawn does), a second sweep must not resume it again; and a
    # non-parked record is never resumed.
    _d = _tf.mkdtemp(prefix="sf-e94969-e-")
    S.SUBAGENT_DIR = _d
    _stub_dir[0] = _d
    _write_rec(_d, "sub_dup", created=1000.0)
    _write_rec(_d, "sub_done", created=1000.0, termination="completed")
    _reset_calls()
    _clear_on_resume[0] = True
    _r1 = S.resume_parked()
    _r2 = S.resume_parked()
    check("D5a second sweep does not re-resume an already-resumed record (no duplicate)",
          [x["id"] for x in (_r1.get("resumed") or [])] == ["sub_dup"]
          and (_r2.get("resumed") or []) == [] and [c["id"] for c in _calls] == ["sub_dup"],
          str(_r1)[:200] + " / " + str(_r2)[:200] + " calls=" + str(_calls)[:200])
    check("D5b a non-parked record is never resumed", "sub_done" not in [c["id"] for c in _calls], str(_calls)[:200])
    _clear_on_resume[0] = False

    # (f) background=True returns promptly and delivers via on_done
    _d = _tf.mkdtemp(prefix="sf-e94969-f-")
    S.SUBAGENT_DIR = _d
    _stub_dir[0] = _d
    _write_rec(_d, "sub_bg", created=1000.0)
    _reset_calls()
    _sleep_s[0] = 2.0
    _done_evt = _threading.Event()
    _done_box = {}

    def _on_done(_res):
        _done_box["r"] = _res
        _done_evt.set()

    _t0 = _time.time()
    _r = S.resume_parked(background=True, on_done=_on_done, timeout_s=10)
    _elapsed = _time.time() - _t0
    _got = _done_evt.wait(timeout=8)
    _sleep_s[0] = 0.0
    check("D6a background=True returns promptly (does not wait for the resume)",
          _r.get("background") is True and _r.get("resumed") == [] and _elapsed < 1.0,
          str(_r)[:200] + " elapsed=%.2f" % _elapsed)
    check("D6b background sweep delivers the resumed result via on_done",
          _got and [x["id"] for x in ((_done_box.get("r") or {}).get("resumed") or [])] == ["sub_bg"],
          str(_done_box)[:300])
    # ---- E: edge pins the first pass left open ----------------------------
    # (a2) at/after the `before` cut is SKIPPED: a run parked by THIS boot
    # (created >= cut) must never be re-entered by the same boot's sweep.
    _d = _tf.mkdtemp(prefix="sf-e94969-e2-")
    S.SUBAGENT_DIR = _d
    _stub_dir[0] = _d
    _write_rec(_d, "sub_before", created=1000.0)
    _write_rec(_d, "sub_atcut", created=1500.0)
    _write_rec(_d, "sub_after", created=2000.0)
    _reset_calls()
    _r = S.resume_parked(before=1500.0)
    check("E1a record older than before IS resumed", [x["id"] for x in (_r.get("resumed") or [])] == ["sub_before"], str(_r)[:300])
    check("E1b record AT the before cut is skipped (never re-enter this boot)", "sub_atcut" not in [c["id"] for c in _calls], str(_calls)[:300])
    check("E1c record after the before cut is skipped", "sub_after" not in [c["id"] for c in _calls], str(_calls)[:300])

    # (b2) max_n=2 resumes at most 2 of 4; max_n=None falls back to the default 3
    # (explicit None check: 0 disables, None means default — not `max_n or 3`).
    _d = _tf.mkdtemp(prefix="sf-e94969-e3-")
    S.SUBAGENT_DIR = _d
    _stub_dir[0] = _d
    for _sid in ("sub_m1", "sub_m2", "sub_m3", "sub_m4"):
        _write_rec(_d, _sid, created=1000.0)
    _reset_calls()
    _r = S.resume_parked(max_n=2)
    check("E2a max_n=2 resumes at most 2 parked records",
          len(_r.get("resumed") or []) == 2 and len(_calls) == 2, str(_r)[:300] + " calls=" + str(_calls)[:200])
    _reset_calls()
    _r = S.resume_parked(max_n=None)
    check("E2b max_n=None uses the default bound of 3", len(_r.get("resumed") or []) == 3 and len(_calls) == 3, str(_r)[:300])

    # (d) shape + malformed records never raise: unreadable/non-dict files are
    # passed over, records without id/goal land in skipped, a raising or
    # refusing resume() lands in skipped, and a good record still resumes.
    _d = _tf.mkdtemp(prefix="sf-e94969-e4-")
    S.SUBAGENT_DIR = _d
    _stub_dir[0] = _d
    _write_rec(_d, "sub_good", created=1000.0)
    with open(os.path.join(_d, "zz_badjson.json"), "w", encoding="utf-8") as f:
        f.write("{not json")
    with open(os.path.join(_d, "zz_list.json"), "w", encoding="utf-8") as f:
        f.write("[1, 2, 3]")
    _write_rec(_d, "sub_nogoal", created=1000.0, goal="   ")
    _write_rec(_d, "sub_raises", created=1000.0)
    _write_rec(_d, "sub_refused", created=1000.0)

    def _flaky_resume(sid, goal, **kw):
        if sid == "sub_raises":
            raise RuntimeError("boom-resume")
        if sid == "sub_refused":
            return {"subagent_id": sid, "run_id": None, "error": "refused-x"}
        return _stub_resume(sid, goal, **kw)

    S.resume = _flaky_resume
    _reset_calls()
    try:
        _r = S.resume_parked(max_n=10)
        _raised = None
    except Exception as _e:  # noqa: BLE001
        _r, _raised = {}, _e
    finally:
        S.resume = _stub_resume
    check("E3a malformed/raising records never raise out of resume_parked", _raised is None, str(_raised))
    check("E3b return shape is {resumed:[...], skipped:[...]}",
          isinstance(_r, dict) and set(_r.keys()) == {"resumed", "skipped"}
          and isinstance(_r.get("resumed"), list) and isinstance(_r.get("skipped"), list), str(_r)[:300])
    check("E3c the good record still resumes despite malformed neighbours",
          [x["id"] for x in (_r.get("resumed") or [])] == ["sub_good"], str(_r)[:300])
    _skipped_ids = [x.get("id") for x in (_r.get("skipped") or [])]
    check("E3d no-goal / raising / refused records are reported in skipped",
          "sub_nogoal" in _skipped_ids and "sub_raises" in _skipped_ids and "sub_refused" in _skipped_ids, str(_r)[:400])

    # per-run timeout: a resume() that hangs past timeout_s is reported as
    # skipped ("resume timeout") instead of blocking the boot sweep.
    _d = _tf.mkdtemp(prefix="sf-e94969-e5-")
    S.SUBAGENT_DIR = _d
    _stub_dir[0] = _d
    _write_rec(_d, "sub_slow", created=1000.0)
    _reset_calls()
    _sleep_s[0] = 1.5
    _t0 = _time.time()
    _r = S.resume_parked(timeout_s=0.2)
    _elapsed = _time.time() - _t0
    _sleep_s[0] = 0.0
    check("E4a a resume exceeding timeout_s is skipped as 'resume timeout'",
          (_r.get("resumed") or []) == [] and any(x.get("why") == "resume timeout" for x in (_r.get("skipped") or [])), str(_r)[:300])
    check("E4b the timed-out sweep returns promptly (does not wait out the resume)", _elapsed < 1.0, "elapsed=%.2f" % _elapsed)
finally:
    S.resume = _old_resume
    S.SUBAGENT_DIR = _old_dir2

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) and RESULTS else 1)
