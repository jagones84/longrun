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

# ---- 6. the identifier is a CLOSED set, and the probe cannot be broken ------
check("F1 an unknown stop_reason becomes a typed bucket, never a raw ledger string",
      LF.end_class("done", "some_weird_stop") == LF.END_OTHER,
      LF.end_class("done", "some_weird_stop"))
check("F2 a goal verdict outranks a generic error outcome",
      LF.end_class("error", "goal_reached", {"verified": True}) == LF.END_GOAL_REACHED
      and LF.end_class("error", "goal_reached", {"verified": False})
      == LF.END_GOAL_UNVERIFIED)
check("F3 snapshot() is total: an empty/unknown session answers instead of raising",
      isinstance(LF.snapshot(""), dict) and LF.snapshot("nope")["status"] == LF.END_IDLE
      and LF.snapshot("nope")["end"] == LF.END_IDLE)

# a malformed stored goal must not raise inside the probe
try:
    GOAL.save({"session": "sess-bad", "objective": "x", "status": "active",
               "turns": "not-a-number"})
    _bad = LF.snapshot("sess-bad")
    _bad_ok = isinstance(_bad, dict) and _bad.get("end") is not None
except Exception as _exc:  # noqa: BLE001 — the defect under test
    _bad_ok, _bad = False, repr(_exc)
check("F4 malformed stored data does not raise out of the probe", _bad_ok, _bad)

# ---- 7. todo counters never double-count a `doing` node -------------------
_g2 = taskgraph.ensure("sess-cnt", session_id="sess-cnt")
taskgraph.add_node(_g2, "a", source="model")
taskgraph.add_node(_g2, "b", source="model")
_nodes = taskgraph.plan_nodes(_g2)
taskgraph.update_node(_g2, _nodes[0].get("id"), status="doing")
taskgraph.update_node(_g2, _nodes[1].get("id"), status="done",
                      evidence="done in the pin")
taskgraph.save(_g2)
_td = LF.snapshot("sess-cnt").get("todos") or {}
check("G1 open + doing + done == total (a doing node is not also open)",
      (_td.get("open", 0) + _td.get("doing", 0) + _td.get("done", 0)) == _td.get("total", -1)
      and _td.get("doing") == 1 and _td.get("done") == 1, _td)

# ---- 8. a session with a turn in flight reads as RUNNING -------------------
from longrun.core import events as EV  # noqa: E402
EV.register_active("sess-run", {"ts": 1.0}, turn_id="t-run")
try:
    _run_life = LF.snapshot("sess-run")
finally:
    EV.forget_session_runtime("sess-run")
check("H1 an in-flight turn reads status=running and end=running",
      _run_life.get("status") == "running" and _run_life.get("end") == LF.END_RUNNING,
      _run_life)
check("H2 the same session is idle again once the turn deregisters",
      LF.snapshot("sess-run").get("status") == "idle")

# ---- 9. the LIST ROW reads the LIVE ledger, never the stamped copy --------
from longrun.model import runmetrics as RM  # noqa: E402
RM.finish(SID, outcome="done", stop_reason="budget", steps=1, iterations=1, model="m")
_rows = {r.get("id"): r for r in (ST.list_sessions() or [])}
check("I1 the list row's end follows the LIVE ledger without a save_session",
      ((_rows.get(SID) or {}).get("lifecycle") or {}).get("end") == LF.END_BUDGET,
      (_rows.get(SID) or {}).get("lifecycle"))

# ---- 10. an explicit stop outranks a generic `outcome=error` ----------------
check("J1 a budget stop that also recorded outcome=error is a BUDGET end",
      LF.end_class("error", "budget") == LF.END_BUDGET
      and LF.end_class("error", "user_stop") == LF.END_USER_STOP
      and LF.end_class("error", "blocked") == LF.END_BLOCKED,
      (LF.end_class("error", "budget"), LF.end_class("error", "user_stop")))
check("J2 a bare error outcome with no explicit stop is still model_error",
      LF.end_class("error", None) == LF.END_ERROR
      and LF.end_class("error", "error") == LF.END_ERROR)

# ---- 11. the list row normalises the stop like the snapshot does -----------
RM.finish(SID, outcome="error", stop_reason="  GOAL_REACHED  ", steps=1,
          iterations=1, model="m")
_live_rows = {r.get("id"): r for r in (ST.list_sessions() or [])}
_row_end = ((_live_rows.get(SID) or {}).get("lifecycle") or {}).get("end")
check("K1 a differently-cased goal_reached verdict reads the same on the row",
      _row_end == LF.snapshot(SID).get("end")
      and _row_end in (LF.END_GOAL_REACHED, LF.END_GOAL_UNVERIFIED), _row_end)

# ---- 12. the todo counters always account for every node ------------------
_g3 = taskgraph.ensure("sess-other", session_id="sess-other")
taskgraph.add_node(_g3, "a", source="model")
_n3 = taskgraph.plan_nodes(_g3)
taskgraph.update_node(_g3, _n3[0].get("id"), status="cancelled")
taskgraph.save(_g3)
_td3 = LF.snapshot("sess-other").get("todos") or {}
check("L1 open+doing+done+other == total even with a cancelled node",
      (_td3.get("open", 0) + _td3.get("doing", 0) + _td3.get("done", 0)
       + _td3.get("other", 0)) == _td3.get("total", -1) and _td3.get("other") == 1,
      _td3)

shutil.rmtree(TMP, True)
print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
