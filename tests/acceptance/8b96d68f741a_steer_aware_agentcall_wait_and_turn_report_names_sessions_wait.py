#!/usr/bin/env python3
"""8b96d68f741a — steer-aware agentcall/job waits + turn report names sessions.wait.

WHY (autodebug 20261229-1855): _job_wait slept 2s up to 3600s and wait_on looped
up to 900s with no steer check, so a steer to a caller blocked in agentcall.wait
was invisible until return; and inbox.report picked monitor from job, so a peer
TURN named job.get/job.wait (not_found) instead of sessions.wait.

Run: python3 tests/acceptance/8b96d68f741a_steer_aware_agentcall_wait_and_turn_report_names_sessions_wait.py
"""
import atexit, os, shutil, sys, tempfile, threading, time
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="lr-8b96-")
atexit.register(lambda: shutil.rmtree(TMP, ignore_errors=True))
for _k in ("CONFIG_DIR","SESSIONS_DIR","GRAPH_DIR","EDITS_DIR","RUNS_DIR","WORKSPACES_ROOT","THREADS_DIR","DATA_DIR","COSTS_DIR"):
    _p = os.path.join(TMP, _k.lower()); os.environ["LONGRUN_"+_k] = _p; os.makedirs(_p, exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db"); os.environ["LONGRUN_OFFLINE"] = "1"
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.agent import architect as ARCH
from longrun.orchestrate import jobs as jobs_mod
from longrun.util import delivery as DEL, inbox as INBOX, steering
RESULTS = []
def check(name, ok, detail=""):
    RESULTS.append(bool(ok)); print(("PASS " if ok else "FAIL ")+name+((" :: "+str(detail)[:300]) if detail and not ok else ""))
PARENT="caller-sess-8b96"; JID="J8b96fake"; MID="msg-8b96fake"
try:
    turn = INBOX.report("turn", session="peer1", job="x", message_id="m")
    check("R1 turn report names sessions.wait", "sessions.wait" in turn, turn)
    check("R2 turn report does NOT name job.wait", "job.wait" not in turn, turn)
    jobr = INBOX.report("detached", job="J1")
    check("R3 job report still names job.wait", "job.wait" in jobr, jobr)
    check("R4 job report still names job.get monitor", "job.get" in jobr, jobr)
    fake_job={"status":"running","notified":{},"runs":{}}
    _orig_get=jobs_mod.JOBS.get
    jobs_mod.JOBS.get=lambda jid=None,_f=fake_job: dict(_f) if str(jid)==JID else _orig_get(jid)
    try:
        threading.Thread(target=lambda:(time.sleep(0.3),steering.push_steer(PARENT,"redirect now")),daemon=True).start()
        box={}
        def _wj():
            try: box["res"]=ARCH._job_wait({"job":JID,"timeout_secs":30,"_peer_call":True},caller=PARENT)
            except Exception as e: box["err"]=e
        th=threading.Thread(target=_wj,daemon=True); t0=time.time(); th.start(); th.join(5); el=time.time()-t0
        res=box.get("res") or {}
        check("J1 _job_wait returns within ~2s of steer", not th.is_alive() and el<2.0, "el=%.2f alive=%s err=%s"%(el,th.is_alive(),box.get("err")))
        check("J2 _job_wait marks steer_pending, job id kept", res.get("steer_pending") is True and res.get("job")==JID, res)
        check("J3 job still present after steer return", jobs_mod.JOBS.get(JID) is not None and str(jobs_mod.JOBS.get(JID).get("status"))=="running")
    finally:
        jobs_mod.JOBS.get=_orig_get; steering.forget_steers(PARENT)
    rec={"session":"peer-sess-8b96","mode":"steer","state":"running","job":"peerjob","before_messages":0,"created":time.time()}
    with DEL._LOCK: DEL._SENDS[MID]=dict(rec)
    try:
        threading.Thread(target=lambda:(time.sleep(0.3),steering.push_steer(PARENT,"redirect now")),daemon=True).start()
        box={}
        def _wm():
            try: box["res"]=DEL.wait_on(MID,timeout_secs=30,caller_session=PARENT)
            except Exception as e: box["err"]=e
        th=threading.Thread(target=_wm,daemon=True); t0=time.time(); th.start(); th.join(5); el=time.time()-t0
        res=box.get("res") or {}
        check("W1 wait_on returns within ~2s of steer", not th.is_alive() and el<2.0, "el=%.2f alive=%s err=%s"%(el,th.is_alive(),box.get("err")))
        check("W2 wait_on marks steer_pending, message_id kept", res.get("steer_pending") is True and res.get("message_id")==MID, res)
        check("W3 message record still in SENDS", MID in DEL._SENDS)
        res2=DEL.wait_on(MID,timeout_secs=0.6,caller_session="nobody-8b96")
        check("W4 no-steer wait_on times out as running", res2.get("state")=="running" and not res2.get("steer_pending"), res2)
    finally:
        steering.forget_steers(PARENT)
        with DEL._LOCK: DEL._SENDS.pop(MID,None)
finally:
    steering.forget_steers(PARENT)
print("\n%d/%d PASS"%(sum(RESULTS),len(RESULTS))); sys.exit(0 if all(RESULTS) else 1)
