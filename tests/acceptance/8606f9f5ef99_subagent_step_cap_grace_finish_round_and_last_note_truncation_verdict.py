#!/usr/bin/env python3
"""8606f9f5ef99 — the step cap buys ONE finish-only grace round, and a child
truncated at the cap surfaces its last note.

Evidence (2026-12-15, operator): a child that did real work for its whole
budget was reported as `subagent truncated: termination=max_steps` with NOTHING
about where it stopped — the delegating parent had to open the graph trace to
learn what the child had just said in a note. And a child that reached its
final answer one turn AFTER the last budget step lost it entirely: the loop's
`for i in range(max_steps)` ends the run the moment the Nth step returns, so a
finish emitted on the next turn never lands.

Contract pinned here:
  A) a run that uses ALL N working steps and then finishes COMPLETES: the loop
     grants one extra round that may only close the run (the model is really
     asked again — max_steps+1 model calls, not max_steps).
  B) the grace round never executes a tool: a tool answer there is refused,
     nothing runs, and the run still ends `max_steps`.
  C) the grace round is a REAL extra model turn, and exactly N working steps
     ran before it.
  D) `subagent._verdict` on a max_steps child keeps the EXACT prefix
     "subagent truncated: termination=max_steps" and appends a BOUNDED excerpt
     of the child's LAST note, so the parent sees where the child stopped.
  E) scripted runs keep their current edges: a script shorter than the budget
     still auto-finishes on a WORKING step, and a budget-length script with no
     finish still truncates (the grace round synthesises nothing).

Deterministic (scripted actions and a stubbed router, no model, no network),
isolated (throwaway LONGRUN_* dirs).
Run: python3 tests/acceptance/8606f9f5ef99_subagent_step_cap_grace_finish_round_and_last_note_truncation_verdict.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TMP = tempfile.mkdtemp(prefix="sf-8606-")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR",
           "ROLES_DIR", "DATA_DIR", "COSTS_DIR", "THREADS_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_PRICES_FILE"] = os.path.join(TMP, "prices.json")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import api_v02 as API  # noqa: E402
from longrun.core import server as S  # noqa: E402
from longrun.agent import subagent as SA  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# ---- A) a finish after the FULL budget completes (scripted) -----------------
res = API.agent_run_v2(
    "grace: finish after the full budget", max_steps=2,
    script=[{"action": "note", "detail": "step one"},
            {"action": "note", "detail": "step two"},
            {"action": "finish", "summary": "closed after the full budget"}])
check("A1 a finish one turn after the last working step completes the run",
      res.get("termination") == "completed", res.get("termination"))
check("A2 the grace finish summary is verbatim",
      res.get("summary") == "closed after the full budget", res.get("summary"))

# ---- B) the grace round never executes a tool (scripted) ---------------------
_ran = []
_orig_tool = API.tool_action


def _spy(st, tool, args, on_event, workspace=None, hist=None):
    _ran.append(tool)
    return ("obs:%s" % tool, {"tool": tool, "ok": True})


API.tool_action = _spy
try:
    res = API.agent_run_v2(
        "grace: a tool answer is refused", max_steps=2,
        script=[{"action": "note", "detail": "one"},
                {"action": "note", "detail": "two"},
                {"action": "tool", "tool": "fs.read",
                 "args": {"path": "never-open.txt"}}])
finally:
    API.tool_action = _orig_tool
check("B1 the grace-round tool is never executed", _ran == [], _ran)
check("B2 the run is still truncated at the cap",
      res.get("termination") == "max_steps", res.get("termination"))
_refused = ""
for _e in reversed(res.get("trace") or []):
    if _e.get("grace_refused"):
        _refused = str(_e.get("observation") or "")
        break
check("B3 the trace says WHY the tool was refused",
      bool(_refused) and "finish" in _refused.lower(), _refused[:120])

# ---- C/D) the grace round against a STUBBED router (the real model path) ----
_calls = {"n": 0}


def _stream_finish(_msgs, _cand, _on=None, usage=None, cancel=None):
    _calls["n"] += 1
    if _calls["n"] <= 2:
        return '{"action":"note","detail":"working %d"}' % _calls["n"], ""
    return '{"action":"finish","summary":"closed on the grace round"}', ""


def _stream_tool(_msgs, _cand, _on=None, usage=None, cancel=None):
    _calls["n"] += 1
    if _calls["n"] <= 2:
        return '{"action":"note","detail":"working %d"}' % _calls["n"], ""
    return ('{"action":"tool","tool":"fs.read",'
            '"args":{"path":"never-open.txt"}}', "")


_orig_stream = S.router_stream
_orig_graph = S.start_run_graph
S.start_run_graph = lambda *a, **k: None
try:
    S.router_stream = _stream_finish
    res = API.agent_run_v2("grace: real extra model turn", max_steps=2,
                           model="fake:model")
    check("C1 the model is asked max_steps+1 times (the grace round is real)",
          _calls["n"] == 3, _calls["n"])
    check("C2 the grace-round finish completes the run",
          res.get("termination") == "completed", res.get("termination"))
    check("C3 exactly the N working steps ran before the grace round",
          sum(1 for e in (res.get("trace") or [])
              if e.get("action") == "note") == 2,
          [e.get("action") for e in (res.get("trace") or [])])

    _calls["n"] = 0
    _ran.clear()
    API.tool_action = _spy
    S.router_stream = _stream_tool
    res = API.agent_run_v2("grace: stubbed tool answer refused", max_steps=2,
                           model="fake:model")
    check("D1 the stubbed grace-round tool is never executed", _ran == [], _ran)
    check("D2 and the run still truncates",
          res.get("termination") == "max_steps", res.get("termination"))
finally:
    S.router_stream = _orig_stream
    S.start_run_graph = _orig_graph
    API.tool_action = _orig_tool

# ---- E) the truncation verdict surfaces the LAST note -----------------------
ok, err = SA._verdict({"status": "done", "termination": "max_steps",
                       "summary": "stopped at max_steps=2",
                       "trace": [{"action": "note", "i": 1,
                                  "detail": "halfway through the audit",
                                  "observation": "noted"},
                                 {"action": "note", "i": 2,
                                  "detail": "final pass over tests/acceptance",
                                  "observation": "noted"}]})
check("E1 the verdict is a failure", ok is False, (ok, err))
check("E2 the prefix is byte-identical",
      err.startswith("subagent truncated: termination=max_steps"), err)
check("E3 the LAST note's text is surfaced",
      "final pass over tests/acceptance" in err, err)
check("E4 only the LAST note (not earlier ones)",
      "halfway through the audit" not in err, err)
_BOUND = len("subagent truncated: termination=max_steps; last note: ") + 200
check("E5 the excerpt is bounded", len(err) <= _BOUND, len(err))
ok2, err2 = SA._verdict({"status": "done", "termination": "max_steps",
                         "summary": "stopped",
                         "trace": [{"action": "tool", "tool": "fs.read"}]})
check("E6 no notes -> the bare prefix is unchanged",
      err2 == "subagent truncated: termination=max_steps", err2)

# ---- F) end-to-end: a scripted child's own notes reach its verdict ----------
res = API.agent_run_v2(
    "child that never finishes", max_steps=2,
    script=[{"action": "note", "detail": "measured 412 files, half audited"},
            {"action": "note", "detail": "writing the report next"}])
ok, err = SA._verdict(res)
check("F1 the run truncated", res.get("termination") == "max_steps" and ok is False,
      (res.get("termination"), ok, err))
check("F2 the child's last note reached the verdict",
      "writing the report next" in err, err)
check("F3 the earlier note is not quoted",
      "measured 412 files" not in err, err)

# ---- G) the scripted edges stay put -----------------------------------------
res = API.agent_run_v2("edge: budget-length script, no finish", max_steps=1,
                       script=[{"action": "note", "detail": "still working"}])
check("G1 a 1-step run with no finish still truncates (80efa0825f34 goal B)",
      res.get("termination") == "max_steps", res.get("termination"))
res = API.agent_run_v2("edge: short script auto-finishes on a working step",
                       max_steps=3,
                       script=[{"action": "note", "detail": "a"},
                               {"action": "note", "detail": "b"}])
check("G2 a script shorter than the budget still auto-finishes (goal G)",
      res.get("termination") == "completed", res.get("termination"))
res = API.agent_run_v2("edge: clean explicit finish", max_steps=3,
                       script=[{"action": "finish", "summary": "all done"}])
check("G3 an early explicit finish is untouched",
      res.get("termination") == "completed", res.get("termination"))

print("---")
_ok = sum(RESULTS)
print("%d/%d PASS" % (_ok, len(RESULTS)))
sys.exit(0 if _ok == len(RESULTS) else 1)
