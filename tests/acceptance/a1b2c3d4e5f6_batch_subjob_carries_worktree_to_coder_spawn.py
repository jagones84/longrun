#!/usr/bin/env python3
"""a1b2c3d4e5f6 — batch subjob carries worktree to coder spawn (autodebug 20261219-1358).

create() dropped `worktree` and run() never passed worktree= to spawn/resume,
so role=coder in a batch was refused 100%. Pin drives create()+run() with
fake spawn/collect and asserts the hint arrives.
"""
import os, sys
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []
def check(n, ok, d=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + n + ((" :: " + str(d)) if d and not ok else ""))
from longrun.agent import session_jobs as sj
sid = "janitor-test-%s" % os.getpid()
created = sj.create(sid, "aim", [{"label": "w", "aim": "do it", "role": "coder", "worktree": "/tmp/fake-wt"}])
check("A1 create accepts coder+worktree", bool(created.get("ok")), created)
doc = sj._load(sid)
spec = next(iter((doc.get("subjobs") or {}).values()), None)
check("A2 stored spec carries worktree", bool(spec and spec.get("worktree") == "/tmp/fake-wt"), spec)
captured = {}
def fake_spawn(aim, **kw):
    captured.update(kw); return {"subagent_id": "sub-1"}
def fake_collect(sid_, timeout=None):
    return {"subagent_id": sid_, "status": "done", "result": "ok"}
job = created.get("job") or {}
jid = job.get("id") if isinstance(job, dict) else job
if not jid and created.get("subjobs"):
    jid = created["subjobs"][0].split(".")[0]
sj.run(sid, jid, spawn_fn=fake_spawn, collect_fn=fake_collect)
check("A3 run passes worktree to spawn", captured.get("worktree") == "/tmp/fake-wt", captured)
src = open(os.path.join(REPO, "src/longrun/agent/session_jobs.py")).read()
check("A4 both spawn and resume get worktree=", src.count("worktree=spec.get") >= 2, src.count("worktree=spec.get"))
print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
