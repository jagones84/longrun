#!/usr/bin/env python3
"""e32ebb071ceb — a delegated child carries the session that owns it.

WHY (measured 2026-12-12 on the live checkout): `session_jobs.run` called
`spawn_fn(...)` without `session=`, while the single-subagent path passed it.
`spawn` forwards the value to `agent_run_v2`, which stamps `st.session` — the
ONLY thing `abort_all_runs(only_session=...)` can find a run by. So a batched
child (2+ subagents in one batch) escaped a session-scoped Stop while a single
child did not: the operator pressed Stop and half the fan-out kept decoding.

Run: python3 tests/acceptance/e32ebb071ceb_subagent_session_stop_threading.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.agent import session_jobs as sj  # noqa: E402
from longrun.agent import subagent as sub  # noqa: E402

TMP = tempfile.mkdtemp(prefix="sessj_")
sj.STORE_DIR = TMP


def test_threading():
    """The scheduler must hand the owning session to every child it spawns."""
    captured = {}

    def fake_spawn(aim, **kw):
        captured.update(kw)
        captured["aim"] = aim
        return {"subagent_id": "sub_fake", "run_id": "run_fake"}

    def fake_collect(subagent_id, timeout=None):
        return {"ok": True, "summary": "done", "status": "done", "trace": []}

    created = sj.create("sess_owner", "threading", [
        {"label": "one", "aim": "do the first thing"},
    ])
    check("A0 the SJ is created", bool(created.get("ok")), created)

    ran = sj.run("sess_owner", created.get("job"),
                 spawn_fn=fake_spawn, collect_fn=fake_collect)
    check("A1 the subjob finished", ran.get("ok") is True, ran.get("status"))
    check("A2 spawn received session=<owning session>",
          captured.get("session") == "sess_owner",
          "got %r" % (captured.get("session"),))
    check("A3 spawn still received the aim", "first thing" in str(captured.get("aim")),
          captured.get("aim"))
    check("A4 spawn still received the parent run",
          captured.get("parent_run_id") == "sess_owner", captured.get("parent_run_id"))


def test_record_carries_session():
    """A steer needs an address later: the durable record must keep the session."""
    tmp = tempfile.mkdtemp(prefix="subrec_")
    orig_rec_path = sub.rec_path
    sub.rec_path = lambda sid: os.path.join(tmp, "%s.json" % sid)
    orig_run = sub.api_v02.agent_run_v2
    sub.api_v02.agent_run_v2 = lambda *a, **kw: {"ok": True, "status": "done",
                                                 "summary": "stub", "trace": []}
    try:
        out = sub.spawn("a tiny aim", parent_run_id="sess_owner", max_steps=1,
                        session="sess_owner")
        sid = out.get("subagent_id")
        check("B0 spawn returned an id", bool(sid), out)
        rec = {}
        if sid:
            rec = sub.load_record(sid) or {}
            for _ in range(50):
                if rec.get("status"):
                    break
                import time
                time.sleep(0.02)
                rec = sub.load_record(sid) or {}
        check("B1 the record keeps the session", rec.get("session") == "sess_owner",
              rec.get("session"))
        check("B2 the record keeps the run id", bool(rec.get("run_id")), rec.get("run_id"))
        st = sub.control(sid, "pause")
        check("B3 control reaches a record-backed run (not an unknown id)",
              st.get("error") != "unknown subagent id", st)
        st2 = sub.steer(sid, "shift to the other approach")
        check("B4 steer is addressed through that session", st2.get("ok") is True, st2)
    finally:
        sub.rec_path = orig_rec_path
        sub.api_v02.agent_run_v2 = orig_run


test_threading()
test_record_carries_session()

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
