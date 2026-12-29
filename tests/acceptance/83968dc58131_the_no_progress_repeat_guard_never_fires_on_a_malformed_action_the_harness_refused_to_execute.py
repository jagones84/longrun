#!/usr/bin/env python3
"""83968dc58131 — the repeat guard never fires on an action the harness REFUSED

WHY (measured 2026-12-16, session `architect`, child sub_9d0c5a0f36): a coder
child was killed after 72 steps with

    no progress: 'batch' repeated; concluding run (batch needs a non-empty
    `calls` list of full actions, ...)

It never repeated any WORK. It emitted `{"action":"batch","calls":[]}` twice in a
row, and the no-progress guard (api_v02.py, JAG-58) hashes the whole action —
including a MALFORMED one the harness refused to execute — so two invalid calls
counted as "the model is spinning" and ended a run that still had 9900 steps of
budget. The child's verdict then read `subagent truncated: termination=no_progress`,
which tells the parent the work was a spinner instead of a bad call.

Contract pinned here:
  A. a malformed action (`batch` with an empty `calls` list) is NOT a repeat
     signal: the run takes the refusal as feedback and continues;
  B. the guard still fires on a REAL repeat (the same executable action twice),
     so this is not a weakening of the anti-spin bound;
  C. a refused action is not counted into the repeat signature at all — a valid
action before it and the same valid action after it still count as ONE repeat
     (the refusal sits in between, it does not reset the counter).

Deterministic: the router is stubbed, no model, no network, no server.

Run: python3 tests/acceptance/83968dc58131_the_no_progress_repeat_guard_never_fires_on_a_malformed_action_the_harness_refused_to_execute.py
"""
import os
import sys
import tempfile


REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-83968dc58131-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_EDITS_DIR"] = os.path.join(TMP, "edits")
os.environ["LONGRUN_RUNS_DIR"] = os.path.join(TMP, "runs")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_PROJECTS_DIR"] = os.path.join(TMP, "projects")
os.environ["LONGRUN_COSTS_DIR"] = os.path.join(TMP, "costs")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import api_v02 as A               # noqa: E402
from longrun.core import server as srv_mod          # noqa: E402
from longrun.tools import registry                   # noqa: E402

registry._external_tools = lambda: {}
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _bad():
    return {"thought": "t", "action": "batch", "calls": []}


def _done():
    return {"thought": "t", "action": "finish", "summary": "closed the run"}


def _note(detail):
    return {"thought": "t", "action": "note", "detail": detail}


def _run(actions, max_steps=8):
    """Drive the REAL v2 loop with the loop's OWN `script=` driver (no model).

    `script=` is the deterministic path the loop already owns: a list of action
    dicts, one per step, so no router stub sits between the test and the guard.
    Returns (result, events); the guard announces through the FEED, so publish
    is captured too.
    """
    events = []
    orig_srv = A._srv
    orig_pub = getattr(srv_mod, "publish", None)

    def _fake_publish(kind, **d):
        events.append((kind, d))
        return None

    srv_mod.publish = _fake_publish
    A._srv = lambda: srv_mod
    try:
        out = A.agent_run_v2("83968dc58131 guard", max_steps=max_steps, model="m",
                             script=list(actions),
                             on_event=lambda kind, **d: events.append((kind, d)),
                             session=None)
    finally:
        if orig_pub is not None:
            srv_mod.publish = orig_pub
        A._srv = orig_srv
    return out, events


# ---- A: two refusals in a row must NOT end the run -------------------------
out, ev = _run([_bad(), _bad(), _bad(), _note("still working"), _done()])
check("A1 the run is not killed as no_progress on malformed actions",
      out.get("termination") != "no_progress",
      "termination=%r summary=%r" % (out.get("termination"), out.get("summary")))
check("A2 the run reaches the model's own finish",
      out.get("termination") == "completed", out.get("termination"))
check("A3 every step was really executed (no early stop)",
      len(out.get("trace") or []) >= 4, len(out.get("trace") or []))
check("A4 no agent.no_progress event was published",
      not any(k == "agent.no_progress" for k, _ in ev),
      [k for k, _ in ev if "no_progress" in k])
check("A5 the refusal text still reaches the model as the observation",
      any("non-empty `calls` list" in str((e or {}).get("observation") or "")
          for e in (out.get("trace") or []) if isinstance(e, dict)),
      "the refusal feedback was dropped")

# ---- B: a REAL repeat still trips the guard -------------------------------
out2, ev2 = _run([_note("same note twice"), _note("same note twice"),
                 _note("same note twice"), _done()])
check("B1 the same executable action twice is still no_progress",
      out2.get("termination") == "no_progress", out2.get("termination"))
check("B2 the guard still announces agent.no_progress",
      any(k == "agent.no_progress" for k, _ in ev2), [k for k, _ in ev2])

# ---- C: a refusal does not reset the repeat counter -----------------------
# ONE valid action, a refusal, the SAME valid action: the refusal must not be
# read as "progress", so the two valid actions are still one repeat.
# nudge-then-stop (6352140d9b35): 1st valid runs, refusal doesn't count,
# 2nd valid is nudged (not executed), 3rd valid stops. If refusal reset,
# 3rd would be 2nd (nudge) and _done() would complete.
out3, ev3 = _run([_note("the one valid action"), _bad(),
                 _note("the one valid action"),
                 _note("the one valid action"), _done()])
check("C1 a refused action in between does not reset the repeat count",
      out3.get("termination") == "no_progress",
      "termination=%r summary=%r" % (out3.get("termination"), out3.get("summary")))

# ---- D: through a REAL subagent call --------------------------------------
# The parent-facing contract: a child that sends malformed actions and then
# finishes is a SUCCESSFUL delegation. Before the fix the parent got
# `subagent truncated: termination=no_progress` for a child that never spun.
from longrun.agent import subagent as SA               # noqa: E402

_orig_new_run = api_v02_new_run = A.new_run
_orig_run = A.agent_run_v2
_child_script = [_bad(), _bad(), _note("i am working"), _done()]


def _stub_new_run(goal, model=None, max_steps=6, script=None):
    # the REAL run-state object, so the loop sees the attributes it owns
    return _orig_new_run(goal, model, max_steps, script)


def _scripted_child(goal, max_steps=6, model=None, on_event=None, script=None,
                    run_id=None, **kw):
    # drive the REAL loop with the loop's own `script=` driver
    return _orig_run(goal, max_steps=max_steps, model=model, on_event=on_event,
                     script=list(_child_script), run_id=run_id, session=None)


A.new_run = _stub_new_run
A.agent_run_v2 = _scripted_child
try:
    _sp = SA.spawn("83968dc58131 child probe", max_steps=8)
    _got = SA.collect(_sp.get("subagent_id"), timeout=30) or {}
finally:
    A.new_run = _orig_new_run
    A.agent_run_v2 = _orig_run
    SA._running.clear()

check("D1 the spawned child produces a usable result",
      _got.get("ok") is True, "%r / %r" % (_got.get("ok"), _got.get("error")))
check("D2 the child is not reported as a no_progress truncation",
      "termination=no_progress" not in str(_got.get("error") or ""),
      _got.get("error"))
check("D3 the child ran every scripted step",
      len((_got.get("result") or {}).get("trace") or []) >= 4,
      len((_got.get("result") or {}).get("trace") or []))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
