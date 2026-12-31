#!/usr/bin/env python3
"""7f3a9c1d2e4b — a restart-parked/orphaned subagent SURVIVES via collect().

WHY (operator, 2026-12-31, screenshot: a subagent reported FAILED as
"interrupted by harness restart (parked)" though no restart was seen):
normal session turns resume after a restart, but a subagent child did not
reliably — the boot sweep `resume_parked` runs in the BACKGROUND and AFTER
`inflight.recover` resumes the parent turn, so a parent that collects first
reads the stale parked record and reports FAILED; children killed hard
(status flipped to "interrupted" by `reconcile_orphans`) were never
re-entered at all; and the sweep was capped at 3.

The contract pinned here:
  A  collect() of a PARKED child (termination="parked", no live entry)
     re-enters it through the SAME resume() door the boot sweep uses and
     returns the LIVE result — never the stale FAILED disk answer.
  B  the same for a hard-killed child (status="interrupted") and for a
     still-"running" orphan record.
  C  claim-once: a second collect()/sweep does not spawn a duplicate.
  D  a REFUSED resume falls through to the honest disk answer (ok False,
     interruption named, from_disk) — never "not found", never a hang.
  E  the boot sweep resumes interrupted children too, not only parked.
  F  a completed child is never re-entered by collect().

Deterministic: S.resume stubbed (mimics spawn's durable overwrite + live
entry), temp SUBAGENT_DIR, no model/network/server.
Run: python3 tests/acceptance/7f3a9c1d2e4b_subagent_collect_resumes_restart_parked_child.py
"""
import json
import os
import sys
import tempfile
import threading
import types

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import subagent as S  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


_calls = []
_mode = ["ok"]  # ok | refuse


def _stub_resume(sid, goal, parent_run_id=None, max_steps=None, model=None,
                 role=None, session=None, worktree=None, **_kw):
    _calls.append({"id": sid, "goal": goal, "parent": parent_run_id,
                   "max_steps": max_steps, "model": model, "role": role,
                   "session": session, "worktree": worktree})
    if _mode[0] == "refuse":
        return {"subagent_id": None, "run_id": None, "goal": goal,
                "error": "delegation authority unavailable (stub)"}
    # Mimic spawn(): durable record overwritten live, entry registered.
    rec = {"id": sid, "goal": goal, "status": "done",
           "termination": "completed", "summary": "resumed and done",
           "created": 1000.0, "parent": parent_run_id, "trace": []}
    with open(os.path.join(S.SUBAGENT_DIR, sid + ".json"), "w",
              encoding="utf-8") as f:
        json.dump(rec, f)
    done = threading.Event()
    done.set()
    S._running[sid] = {
        "id": sid, "goal": goal, "parent_run_id": parent_run_id,
        "state": types.SimpleNamespace(id="run-" + sid),
        "done": done, "result": dict(rec), "output_schema": None,
        "acceptance_criteria": [], "goal_mode": False,
        "goal_mode_requested": False, "goal_mode_failed": None,
    }
    return {"subagent_id": sid, "run_id": "run-" + sid, "goal": goal}


def _fresh():
    d = tempfile.mkdtemp(prefix="sf-survive-")
    S.SUBAGENT_DIR = d
    S._running.clear()
    _calls.clear()
    _mode[0] = "ok"
    claimed = getattr(S, "_RESUME_CLAIMED", None)
    if claimed is not None:
        claimed.clear()
    return d


def _write(d, sid, **kw):
    rec = {"id": sid, "goal": "goal-" + sid, "created": 1000.0,
           "parent": "parent-1", "model": "m1", "role": "worker",
           "session": "sess-1", "worktree": None, "max_steps": 7,
           "status": "done", "termination": "parked", "summary": "",
           "trace": []}
    rec.update(kw)
    with open(os.path.join(d, sid + ".json"), "w", encoding="utf-8") as f:
        json.dump(rec, f)
    return rec


_old_resume = S.resume
_old_dir = S.SUBAGENT_DIR
_old_running = dict(S._running)
S.resume = _stub_resume
try:
    # A: parked child — collect re-enters and returns the live result
    _d = _fresh()
    _write(_d, "sub_parked")
    _got = S.collect("sub_parked", timeout=5)
    check("A1 collect(parked) returns the resumed child's live ok result",
          _got.get("ok") is True and _got.get("summary") == "resumed and done",
          str(_got)[:300])
    check("A2 resume() called once with the record's own fields",
          len(_calls) == 1 and _calls[0]["id"] == "sub_parked"
          and _calls[0]["goal"] == "goal-sub_parked"
          and _calls[0]["parent"] == "parent-1"
          and _calls[0]["model"] == "m1" and _calls[0]["role"] == "worker"
          and _calls[0]["session"] == "sess-1"
          and _calls[0]["max_steps"] == 7, str(_calls)[:300])

    # C: claim-once — a second collect serves the completed record, no re-spawn
    _got2 = S.collect("sub_parked", timeout=5)
    check("C1 second collect does not re-resume (no duplicate spawn)",
          len(_calls) == 1 and _got2.get("ok") is True, str(_calls)[:200])

    # B1: hard-killed child (interrupted)
    _d = _fresh()
    _write(_d, "sub_int", status="interrupted", termination=None,
           error="harness restart: the child's process died mid-run")
    _got = S.collect("sub_int", timeout=5)
    check("B1 collect(interrupted) re-enters and returns live ok",
          _got.get("ok") is True and len(_calls) == 1, str(_got)[:300])

    # B2: orphan still marked running
    _d = _fresh()
    _write(_d, "sub_run", status="running", termination=None)
    _got = S.collect("sub_run", timeout=5)
    check("B2 collect(running orphan) re-enters and returns live ok",
          _got.get("ok") is True and len(_calls) == 1, str(_got)[:300])

    # D: refused resume -> honest disk answer, never "not found"
    _d = _fresh()
    _mode[0] = "refuse"
    _write(_d, "sub_ref")
    _got = S.collect("sub_ref", timeout=5)
    check("D1 refused resume falls through to honest interrupted disk answer",
          _got.get("ok") is False and _got.get("from_disk") is True
          and "not found" not in str(_got.get("error") or "")
          and ("interrupt" in str(_got.get("error") or "").lower()
               or "restart" in str(_got.get("error") or "").lower()),
          str(_got)[:300])

    # E: boot sweep resumes interrupted children too
    _d = _fresh()
    _write(_d, "sub_sweep_int", status="interrupted", termination=None)
    _write(_d, "sub_sweep_park", status="done", termination="parked")
    _r = S.resume_parked(max_n=10)
    _resumed_ids = sorted(x["id"] for x in (_r.get("resumed") or []))
    check("E1 sweep resumes parked AND interrupted children",
          _resumed_ids == ["sub_sweep_int", "sub_sweep_park"], str(_r)[:300])

    # F: completed child never re-entered
    _d = _fresh()
    _write(_d, "sub_done", status="done", termination="completed",
           summary="already done")
    _got = S.collect("sub_done", timeout=5)
    check("F1 collect(completed) serves disk result, resume never called",
          _got.get("ok") is True and _got.get("summary") == "already done"
          and _calls == [], str(_got)[:300])

    # G: a hung resume keeps its claim until the thread finishes (review)
    _d = _fresh()
    _write(_d, "sub_hang")
    _started = threading.Event()
    def _hang_resume(sid, goal, **_kw):
        _started.set()
        import time as _t
        _t.sleep(0.8)
        return {"subagent_id": sid, "run_id": "run-" + sid, "goal": goal}
    S.resume = _hang_resume
    _r = S.resume_parked(max_n=5, timeout_s=0.1)
    _claimed_mid = "sub_hang" in getattr(S, "_RESUME_CLAIMED", set())
    _r2 = S.resume_parked(max_n=5, timeout_s=0.1)
    check("G1 a timed-out resume keeps its claim (no duplicate spawn)",
          _claimed_mid and (_r2.get("resumed") or []) == [],
          str(_r)[:200] + " / " + str(_r2)[:200])
    S.resume = _stub_resume
finally:
    S.resume = _old_resume
    S.SUBAGENT_DIR = _old_dir
    S._running.clear()
    S._running.update(_old_running)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) and RESULTS else 1)
