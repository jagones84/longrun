#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (live-test (2026-12-06) bugs: the swapped coordinator and the) — pins wording/structure/call-shape in agent, core; drift reddens it with the behaviour intact
"""cc27c2261779 — live-test (2026-12-06) bugs: the swapped coordinator and the
unattended worker that could not even run a read-only tool.

A single LIVE session (team lead A54-style: create a team, hand a job down,
have the workers inspect and write a report) surfaced three defects. This test
locks their fixes, deterministically (no model, no server, no network).

1. COORDINATOR SWAPPED (jobs.py). A job may name a coordinator that is not in
   its explicit `agents` list (`jobs new --agents A3,A4 --coordinator A2`).
   `_live_sessions` read the roster from `agents` ALONE, so `_run` fell through
   `if coord not in sessions: coord = next(iter(sessions))` and SILENTLY
   PROMOTED THE FIRST WORKER to coordinator: the worker received the
   "You are the COORDINATOR" planning brief, was then excluded from the
   subjobs (a real worker never got its assignment), and the named lead ran
   ZERO turns. `_live_sessions` now includes the coordinator's live session.

2. UNATTENDED WORKER COULD NOT INSPECT (tools/registry.py). A job/routine
   worker turn is AUTONOMOUS — no browser is attached. The M2a taint rule
   suspends standing auto-approvals, and it applied to PROVABLY read-only
   tools too: every `glob.list` / `self.tools` / `agent.list` call went to
   `required` and EXPIRED (nobody to approve). `classify(..., autonomous=True)`
   now exempts a provably read-only action; a mutating action stays suspended.
   The interactive chat path is unchanged (b8d97070114d).

3. COMPOUND READ-ONLY SHELL (tools/registry.py). `cd X && pwd && ls && echo … &&
   find … | wc -l` never matched the anchored single-command `auto_approve`
   patterns, so an ordinary read-only inspection step was escalated to
   `required`. The purity gate (`harness.shellread.reads_only`) now backs the
   decision: a provably pure command is auto-approved; `rm`/`-delete`/`for …; do
   rm …` stay required.

Run: python3 tests/acceptance/cc27c2261779_live_job_coordinator_and_unattended.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-1678-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(TMP, "jobs.json")
for _d in ("cfg", "sessions", "graphs"):
    os.makedirs(os.path.join(TMP, _d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server          # noqa: E402
from longrun.agent import agents         # noqa: E402
from longrun.orchestrate import jobs     # noqa: E402
from longrun.tools import registry       # noqa: E402

registry._external_tools = lambda: {}

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)[:400]) if detail else ""))


# ---- 1) the coordinator that is NOT in `agents` plans; the workers run -------
plan_sessions = []


def _fake_stream(sess, message, model, mark=None, autonomous=False, jid=None,
                 sender=None, subjob=None, plan_only=False, parent_event=None,
                 sender_session=None):
    # 2026-12-13: `jobs._run_agent` now passes `parent_event` (the job-activity
    # bridge d22ec1e9); this double must accept it or every delegated turn dies
    # `TypeError: unexpected keyword 'parent_event'` and no brief ever lands.
    # 2026-12-27: `_run_agent` also forwards `sender_session=`; accept it too.
    if "You are the COORDINATOR" in (message or ""):
        plan_sessions.append(sess["id"])
    server.append_message(sess, "user", message,
                          meta=({"sender": sender, "subjob": subjob}
                                if (sender or subjob) else None))
    server.append_message(sess, "assistant", "FAKE[%s]" % subjob)
    yield "event: done\ndata: {}\n\n"


server.chat_stream_gen = _fake_stream

server.get_or_create_session("sessC", "Lead")
server.get_or_create_session("sessW1", "One")
server.get_or_create_session("sessW2", "Two")
C = agents.REGISTRY.designate("sessC", name="Lead", role="Head")["agent"]["id"]
W1 = agents.REGISTRY.designate("sessW1", name="One", role="Practical",
                               reports_to=C)["agent"]["id"]
W2 = agents.REGISTRY.designate("sessW2", name="Two", role="Practical",
                               reports_to=C)["agent"]["id"]

# The coordinator is NOT listed among the workers (the live `jobs new` shape).
made = jobs.JOBS.create("produce a small report", coordinator=C, agents=[W1, W2])
check("A0 the job was created", made.get("ok") and made.get("job", {}).get("id"),
      str(made.get("error")))
JID = made["job"]["id"]
check("A1 the stored coordinator is C and C is NOT in agents",
      made["job"].get("coordinator") == C and C not in (made["job"].get("agents") or []),
      str(made["job"].get("agents")))

jobs.JOBS._run(JID)
job = jobs.JOBS.get(JID) or {}

check("B1 the COORDINATOR brief went to the LEAD's session, not a worker",
      plan_sessions == ["sessC"], str(plan_sessions))
_sj = (job.get("subjobs") or {})
_sj_agents = {s.get("agent") for s in _sj.values()}
check("B2 BOTH workers got a subjob (the lead swallowed none)",
      _sj_agents == {W1, W2}, str({k: v.get("agent") for k, v in _sj.items()}))
check("B3 the coordinator is NOT minted as a subjob",
      C not in _sj_agents, str(_sj_agents))
_runs = job.get("runs") or {}
check("B4 the lead ran (planning + synthesis) and both workers ran",
      C in _runs and W1 in _runs and W2 in _runs, str(sorted(_runs)))
check("B5 the job closed done",
      job.get("status") == "done", str(job.get("status")))

# ---- 2) unattended turns may INSPECT; mutations stay suspended --------------
MEM = "## Memory \u2014 self-distilled lessons (your own past reflections; verify before relying)\n- x"
TAINT = [{"role": "system", "content": MEM}]

_d_req, _r_req = registry.classify("glob.list", {"pattern": "**/*.py", "root": "."}, hist=TAINT)
check("C1 interactive (autonomous=False): a read-only tool is suspended",
      _d_req == "required" and "standing auto-approval suspended" in _r_req,
      "%s %s" % (_d_req, _r_req))

for _t, _a in (("glob.list", {"pattern": "**/*.py", "root": "."}),
               ("self.tools", {"query": "todo write"}),
               ("agent.list", {})):
    _d, _r = registry.classify(_t, _a, hist=TAINT, autonomous=True)
    check("C2 unattended (autonomous=True): %s is allowed to inspect" % _t,
          _d == "auto", "%s %s" % (_d, _r))

_d_mut, _r_mut = registry.classify("shell.exec", {"command": "rm -rf build"},
                                   hist=TAINT, autonomous=True)
check("C3 unattended: a MUTATING action stays suspended",
      _d_mut == "required", "%s %s" % (_d_mut, _r_mut))

# ---- 3) a compound READ-ONLY shell command is auto-approved -----------------
_d_ok, _r_ok = registry.classify(
    "shell.exec", {"command": "cd /repo && pwd && ls src | wc -l && echo done"})
check("D1 a compound read-only command is auto-approved",
      _d_ok == "auto", "%s %s" % (_d_ok, _r_ok))
_d_rm, _r_rm = registry.classify("shell.exec", {"command": "cd /repo && rm -rf x"})
check("D2 a compound command carrying a write is refused",
      _d_rm != "auto", "%s %s" % (_d_rm, _r_rm))
_d_loop, _r_loop = registry.classify(
    "shell.exec", {"command": "for f in *.py; do rm $f; done"})
check("D3 a shell loop carrying a write is refused",
      _d_loop != "auto", "%s %s" % (_d_loop, _r_loop))

# ---- wiring pins (the two production doors pass `autonomous` through) ------
_api_src = open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"),
                encoding="utf-8").read()
check("E1 gated_call forwards autonomous to classify",
      "autonomous=autonomous)" in _api_src.replace(" ", "")
      or "autonomous=autonomous)" in _api_src)
_agent_src = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
                  encoding="utf-8").read()
check("E2 the chat loop hands its autonomous flag to gated_call",
      _agent_src.count("autonomous=autonomous") >= 2, _agent_src.count("autonomous=autonomous"))

print("\n---")
ok = sum(1 for r in results if r)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
