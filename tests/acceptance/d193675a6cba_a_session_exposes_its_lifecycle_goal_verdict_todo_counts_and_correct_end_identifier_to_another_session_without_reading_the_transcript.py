#!/usr/bin/env python3
"""d193675a6cba — a session exposes its lifecycle, goal verdict, todo counts and
correct-end identifier to ANOTHER session without reading the transcript (J16.1 A).

WHY: session info (goal achieved or not, did the turn reach its end, HOW the last
turn ended) lived in three side stores (goals/, graphs/, runs/) that no door
joined, so answering "is that session's goal done, and how did its last turn
end?" forced a full transcript read. Now the session DOCUMENT carries a live
`lifecycle` snapshot (stamped by `save_session`), and the `sessions` namespace
exposes it: `sessions.lifecycle {session}` plus the block on `sessions.peek`,
with todos/justifications still on the peek (the thread ledger).

Deterministic: temp dirs, no model, no network, no server.
Run: python3 tests/acceptance/d193675a6cba_a_session_exposes_its_lifecycle_goal_verdict_todo_counts_and_correct_end_identifier_to_another_session_without_reading_the_transcript.py
"""
import os
import shutil
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="sf-life-")
for key in ("DATA_DIR", "SESSIONS_DIR", "DB", "GRAPH_DIR", "RUNS_DIR", "THREADS_DIR",
            "GOALS_DIR"):
    os.environ.setdefault("LONGRUN_" + key, os.path.join(TMP, key.lower()))
os.environ["LONGRUN_DATA_HOME"] = os.path.join(TMP, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_RUNS_DIR"] = os.path.join(TMP, "runs")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
for d in ("data", "sessions", "graphs", "runs"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


from longrun.memory import lifecycle as LF      # noqa: E402
from longrun.memory import stores as ST         # noqa: E402
from longrun.model import runmetrics            # noqa: E402
from longrun.plan import goal as GOAL           # noqa: E402
from longrun.plan import taskgraph              # noqa: E402
from longrun.tools import tools as T            # noqa: E402

# ---- 1. the correct-end vocabulary is typed and distinct -------------------
check("A1 a verified goal_reached is its own end identifier",
      LF.end_class("done", "goal_reached", {"verified": True}) == LF.END_GOAL_REACHED)
check("A2 a complete list whose goal is NOT verified is goal_unverified, never reached",
      LF.end_class("done", "goal_reached", {"verified": False}) == LF.END_GOAL_UNVERIFIED
      and LF.end_class("done", "goal_unverified") == LF.END_GOAL_UNVERIFIED)
check("A3 incomplete / budget / user_stop / error / blocked / no_progress map",
      LF.end_class("done", "incomplete") == LF.END_INCOMPLETE
      and LF.end_class("done", "budget") == LF.END_BUDGET
      and LF.end_class("done", "user_stop") == LF.END_USER_STOP
      and LF.end_class("error", "error") == LF.END_ERROR
      and LF.end_class("done", "blocked") == LF.END_BLOCKED
      and LF.end_class("done", "no_progress") == LF.END_NO_PROGRESS)

# ---- 2. the session DOCUMENT carries the lifecycle parameters -------------- 
SID = "sess-life-a"
sess = ST.get_or_create_session(SID)
sess["messages"] = [{"role": "user", "content": "do the thing"}]
ST.save_session(sess)
check("B1 save_session stamps the lifecycle snapshot on the session document",
      isinstance((ST.load_session(SID) or {}).get("lifecycle"), dict),
      (ST.load_session(SID) or {}).get("lifecycle"))

# ---- 3. another session interviews it, without the transcript ---------------
GOAL.save({"session": SID, "objective": "ship the fix", "status": "completed",
           "created": 1.0, "turns": 3})
graph = taskgraph.ensure(SID, session_id=SID)
taskgraph.add_node(graph, "write the code", source="model")
for n in taskgraph.plan_nodes(taskgraph.load(SID) or {}):
    taskgraph.update_node(graph, n.get("id"), status="done",
                          evidence="tests green")
taskgraph.save(graph)
runmetrics.finish(SID, outcome="done", stop_reason="incomplete", steps=4,
                  iterations=2, model="m")

r = T._sessions({"action": "lifecycle", "session": SID}, "another-session") or {}
life = r.get("lifecycle") or {}
check("C1 sessions.lifecycle answers ok for another session",
      r.get("ok") is True and life.get("session") == SID, r.get("error"))
check("C2 it carries the goal objective, status and plan counts",
      (life.get("goal") or {}).get("objective") == "ship the fix"
      and (life.get("goal") or {}).get("done") == 1,
      life.get("goal"))
check("C3 it carries the todo counters",
      (life.get("todos") or {}).get("done") == 1, life.get("todos"))
check("C4 it carries the last turn's outcome + stop_reason and the end identifier",
      (life.get("last_end") or {}).get("stop_reason") == "incomplete"
      and life.get("end") == LF.END_INCOMPLETE, life.get("last_end"))
check("C5 its text names status, goal and last_end without the transcript",
      "LIFECYCLE" in (r.get("stdout") or "")
      and "ship the fix" in (r.get("stdout") or "")
      and "last_end" in (r.get("stdout") or ""), r.get("stdout"))

# ---- 4. peek carries the same block (reuse, no second implementation) ------
pk = T._sessions({"action": "peek", "session": SID}, "another-session") or {}
check("D1 sessions.peek carries the lifecycle block beside the ledger text",
      pk.get("ok") is True and (pk.get("lifecycle") or {}).get("session") == SID,
      pk.get("lifecycle"))
check("D2 the lifecycle door needs a session (usage error, exit 64)",
      (T._sessions({"action": "lifecycle"}, "x") or {}).get("exit_code") == 64)

# ---- 5. the registry advertises the door -----------------------------------
from longrun.tools import registry as R  # noqa: E402
check("E1 sessions.lifecycle is in the canonical schema map",
      "sessions.lifecycle" in R._build_canonical_schemas(), "missing")
check("E2 it requires the session argument",
      (R._build_canonical_schemas().get("sessions.lifecycle") or {}).get("required")
      == ["session"])
check("E3 the action enum and the guidance name it",
      "lifecycle" in R.LEGACY_SCHEMAS["sessions"]["properties"]["action"]["enum"]
      and bool(R._SUBTOOL_GUIDANCE.get("sessions.lifecycle")))

shutil.rmtree(TMP, True)
print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
