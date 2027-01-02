#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (session status exposes pending inbound + a run/idle/pending state so any agent can see a stuck s) — pins wording/structure/call-shape in tools; drift reddens it with the behaviour intact
"""896cb4daec40 — session status exposes pending inbound + a run/idle/pending state so any agent can see a stuck session

WHY (operator, 2026-12-09): *"cannot the architect and telegram (coordinator agents)
as well as any agents determine the RUN IDLE status of each session?"* The tools
already reported `running`, but NOT the state that actually bit `architect`: a session
that is NOT running yet still HOLDS undelivered instructions (three steers + two
job-completion notices stranded in the in-memory steer inbox while no turn drained
them). `running=false` alone made that look cleanly idle, so nobody could see the
backlog. Locked here:

  A. `steering.pending_count` reports the queued-but-undrained steer count (0 clean).
  B. `harness.status` adds `inbound.pending_steers` and a single `state` word:
     `running` > `idle+pending` > `idle`, and prints both in its one-line stdout.
  C. `sessions {action:"list"}` marks an idle session that holds a backlog with
     `PENDING:N (idle, no turn draining)` instead of showing nothing.

Deterministic: imports stores/steering/tools only. No server, model or network.
Run: python3 tests/acceptance/896cb4daec40_session_status_exposes_pending_inbound_and_a_run_idle_pending_state_so_any_agent_can_see_a_stuck_session.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-pending-")
for _k, _v in {
    "LONGRUN_AGENTS_FILE": TMP + "/agents.json",
    "LONGRUN_SESSIONS_DIR": TMP + "/sessions",
    "LONGRUN_GRAPH_DIR": TMP + "/graphs",
    "LONGRUN_DB": TMP + "/events.db",
    "LONGRUN_CONFIG_DIR": TMP + "/cfg",
    "LONGRUN_JOBS_FILE": TMP + "/jobs.json",
    "LONGRUN_TEAMS_FILE": TMP + "/teams.json",
    "LONGRUN_COSTS_DIR": TMP + "/costs",
    "LONGRUN_THREADS_DIR": TMP + "/threads",
}.items():
    os.environ[_k] = _v
for _d in ("sessions", "graphs", "cfg", "costs", "threads"):
    os.makedirs(os.path.join(TMP, _d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.util import steering as st          # noqa: E402
from longrun.memory import stores                # noqa: E402
from longrun.core import inflight                # noqa: E402
from longrun.tools import tools as T             # noqa: E402

# ---- A. the count -----------------------------------------------------------
st.forget_steers("s1")   # W0: the store, not the old in-memory dicts
check("A1 a clean session reports 0 pending", st.pending_count("s1") == 0)
st.push_steer("s1", "stop the workers")
st.push_steer("s1", "another is taking care")
check("A2 queued steers are counted", st.pending_count("s1") == 2)
check("A3 counting does NOT drain the queue (peek)",
      st.has_steer("s1") is True)

# ---- B. harness.status: idle / idle+pending / running ----------------------
stores.save_session({"id": "s1", "title": "Arch",
                     "messages": [{"role": "user", "content": "hi", "ts": 1.0}],
                     "model": "m", "workspace": TMP})
inflight.snapshot = lambda: {}
out = T._harness_status("s1")
check("B1 idle + backlog => state 'idle+pending'",
      out.get("state") == "idle+pending" and (out.get("inbound") or {}).get("pending_steers") == 2,
      (out.get("state"), out.get("inbound")))
check("B2 the one-line stdout shows state and pending",
      "state=idle+pending" in (out.get("stdout") or "")
      and "pending=2" in (out.get("stdout") or ""), out.get("stdout"))

inflight.snapshot = lambda: {"s1": {"ts": 1}}
check("B3 a running turn wins the state word",
      T._harness_status("s1").get("state") == "running")

st.forget_steers("s1")
inflight.snapshot = lambda: {}
out3 = T._harness_status("s1")
check("B4 idle with nothing queued => clean 'idle'",
      out3.get("state") == "idle" and (out3.get("inbound") or {}).get("pending_steers") == 0)

# ---- C. sessions list marks an idle backlog --------------------------------
TOOLS_SRC = open(os.path.join(REPO, "src", "longrun", "tools", "tools.py"),
                 encoding="utf-8").read()
check("C1 the list uses the SAME pending_count",
      "pending_count(r.get(\"id\"))" in TOOLS_SRC)
check("C2 the list marks an idle backlog with a PENDING line",
      "| PENDING:%d (idle, no turn draining)" in TOOLS_SRC)
check("C3 RUNNING still wins when a turn is active",
      'if r.get("running"):\n            _state = " | RUNNING"' in TOOLS_SRC
      or '_state = " | RUNNING"' in TOOLS_SRC)

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
