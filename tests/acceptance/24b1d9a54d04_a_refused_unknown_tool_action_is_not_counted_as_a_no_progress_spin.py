#!/usr/bin/env python3
"""24b1d9a54d04 — a refused unknown-tool action is not counted as a no-progress spin

WHY (measured 2026-12-16, session ASKME 76c7c41238a9, ROOT-CAUSE-DIG img2):
a subagent child emitted {"action":"tool","tool":"calls",...} twice — the model
flattened the `batch` envelope's `calls` key into a tool name. The harness
REFUSED both as `unknown tool 'calls'`, but the JAG-58 no-progress guard in
api_v02.py hashed the refused actions into the repeat signature (its
malformed-skip, 83968dc58131, covered only an empty `batch`), so the run died
as `termination=no_progress`; session_jobs then buried the child's 50 steps as
`subagent truncated: termination=no_progress` and blocked its dependents.
A refusal is feedback, not spin — exactly the 83968dc58131 contract, extended
to refused tool actions.

Contract pinned here:
  A. two refused unknown-tool actions in a row do NOT end the run;
  B. a REAL repeat (same executable action twice) still trips the guard;
  C. a refusal between two identical valid actions does not reset the count.

Deterministic: the loop's own `script=` driver, no model, no network.
Run: python3 tests/acceptance/24b1d9a54d04_a_refused_unknown_tool_action_is_not_counted_as_a_no_progress_spin.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-24b1d9a54d04-")
for k, sub in (("LONGRUN_CONFIG_DIR", "cfg"), ("LONGRUN_SESSIONS_DIR", "sessions"),
               ("LONGRUN_EDITS_DIR", "edits"), ("LONGRUN_RUNS_DIR", "runs"),
               ("LONGRUN_DATA_DIR", "data"), ("LONGRUN_GRAPH_DIR", "graphs"),
               ("LONGRUN_PROJECTS_DIR", "projects"), ("LONGRUN_COSTS_DIR", "costs")):
    os.environ[k] = os.path.join(TMP, sub)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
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
    # the exact flattening from the ASKME dig: `calls` became a tool name
    return {"thought": "t", "action": "tool", "tool": "calls",
            "args": {"calls": []}}


def _done():
    return {"thought": "t", "action": "finish", "summary": "closed the run"}


def _note(detail):
    return {"thought": "t", "action": "note", "detail": detail}


def _run(actions, max_steps=8):
    events = []
    orig_srv = A._srv
    orig_pub = getattr(srv_mod, "publish", None)

    def _fake_publish(kind, **d):
        events.append((kind, d))
        return None

    srv_mod.publish = _fake_publish
    A._srv = lambda: srv_mod
    try:
        out = A.agent_run_v2("24b1d9a54d04 guard", max_steps=max_steps, model="m",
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
check("A1 the run is not killed as no_progress on refused unknown-tool actions",
      out.get("termination") != "no_progress",
      "termination=%r summary=%r" % (out.get("termination"), out.get("summary")))
check("A2 the run reaches the model's own finish",
      out.get("termination") == "completed", out.get("termination"))
check("A3 no agent.no_progress event was published",
      not any(k == "agent.no_progress" for k, _ in ev),
      [k for k, _ in ev if "no_progress" in k])
check("A4 the unknown-tool refusal still reaches the model as the observation",
      any("unknown tool" in str((e or {}).get("observation") or "")
          for e in (out.get("trace") or []) if isinstance(e, dict)),
      "the refusal feedback was dropped")

# ---- B: a REAL repeat still trips the guard -------------------------------
out2, ev2 = _run([_note("same note twice"), _note("same note twice"),
                  _note("same note twice"), _done()])
check("B1 the same executable action twice is still no_progress",
      out2.get("termination") == "no_progress", out2.get("termination"))

# ---- C: a refusal does not reset the repeat counter -----------------------
# nudge-then-stop (6352140d9b35): 1st valid runs, 2nd valid is nudged (not
# executed), 3rd valid stops. If the refusal reset the count, the 3rd valid
# would be only the 2nd after the reset (a nudge) and _done() would complete.
out3, ev3 = _run([_note("the one valid action"), _bad(),
                  _note("the one valid action"),
                  _note("the one valid action"), _done()])
check("C1 a refused action in between does not reset the repeat count",
      out3.get("termination") == "no_progress",
      "termination=%r summary=%r" % (out3.get("termination"), out3.get("summary")))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
