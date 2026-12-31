#!/usr/bin/env python3
"""5765337b8db0 - agentcall/job worker must not report done while session turn still runs.

Measured on J62 (autodebug 20261230-1555): job.wait returned done with the
worker's first interim reply while sessions.lifecycle still showed TURN RUNNING.
_run_agent returned as soon as chat_stream_gen drained; the chat worker puts its
None sentinel before its finally redelivers a stranded steer as a follow-on turn.

Invariant: _run_agent does not return while events.session_active(sid) is true;
it waits for the session turn to end, then reads the finished turn's reply.

Deterministic: temp stores, fake server whose stream drains instantly while a
follow-on turn stays registered active, no model, no network.
Run: python3 tests/acceptance/5765337b8db0_agentcall_job_does_not_report_done_while_worker_session_turn_still_running.py
"""
import os, sys, tempfile, threading, time
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-5765337b8db0-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
os.environ["LONGRUN_TEAMS_FILE"] = os.path.join(TMP, "teams.json")
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(TMP, "jobs.json")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_GRAPH_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.agent import agents as AG
from longrun.core import events as EV
from longrun.orchestrate import jobs as JM
results = []
def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))
AID = AG.REGISTRY.designate("s-5765337b8db0", name="Worker5765")["agent"]["id"]
SID = AG.REGISTRY.resolve(AID)["session"]
class FakeSrv:
    def __init__(self, follow_on=True):
        self.messages = []; self.follow_on = follow_on; self.tok = object()
    def get_or_create_session(self, sid): return {"id": sid}
    def load_session(self, sid): return {"messages": list(self.messages)}
    def chat_stream_gen(self, sess, message, model, mark=None, **kw):
        self.messages.append({"role": "user", "content": message})
        self.messages.append({"role": "assistant", "content": "Let me check the event log first."})
        if self.follow_on:
            EV.register_active(SID, {"ev0": 0, "ts": time.time(), "started_ts": time.time(), "tok": self.tok})
            def finish():
                time.sleep(1.0)
                self.messages.append({"role": "assistant", "content": "The real final result is here.\n\nSTATUS: DONE"})
                try: EV.turn_end(SID, self.tok, publish_done=False)
                except Exception: pass
            threading.Thread(target=finish, daemon=True).start()
        yield "event: done\ndata: {}\n\n"
_real = JM._srv
try:
    fake = FakeSrv(True); JM._srv = lambda: fake
    t0 = time.time(); reply = JM.JOBS._run_agent(SID, "do the work"); elapsed = time.time() - t0
finally: JM._srv = _real
check("A1 _run_agent waits for still-running session turn", elapsed >= 0.9, "elapsed=%.2fs" % elapsed)
check("A2 reply is finished turn's, not interim", "real final result" in (reply or ""), (reply or "")[:120])
check("A3 session inactive when _run_agent returns", not EV.session_active(SID), EV.session_active(SID))
try:
    fake2 = FakeSrv(False); JM._srv = lambda: fake2
    t0 = time.time(); reply2 = JM.JOBS._run_agent(SID, "quick work"); elapsed2 = time.time() - t0
finally: JM._srv = _real
check("B1 no follow-on turn: returns promptly", elapsed2 < 0.9 and "event log" in (reply2 or ""), "elapsed=%.2fs reply=%s" % (elapsed2, (reply2 or "")[:80]))
print("%d/%d checks passed" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
