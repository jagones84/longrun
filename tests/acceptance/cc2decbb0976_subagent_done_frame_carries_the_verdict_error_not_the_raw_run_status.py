#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — stale-verdict family: asserts the exact `_verdict(...)` call shape in source; a deliberate signature change reddens it with behaviour intact (run 2027-01-01_030636Z)
"""cc2decbb0976 — the subagent.done frame carries the verdict, not the raw run status

WHY (operator 2026-12-14): a batch child cut by the harness anti-spin guard
(`status "done"`, `termination "no_progress"`) painted the card as a SUCCESS — the
`subagent.done` frame carried only the raw run `status` ("done"), and the WebUI
read it as ok. The honest verdict (`subagent._verdict`) already existed and was
used by the collector; it just was not on the DONE frame.

Two halves:
  A. STATIC — `spawn` emits the frame with the SAME `_verdict` the collector uses:
     `ok=_v_ok, error=_v_err`.
  B. BEHAVIOUR — the REAL `spawn` run against a stubbed provider emits a done frame
     that is `ok=False` + a reason naming the termination for a `no_progress`/`max_steps`
     cut, and `ok=True` for a clean completion. The allowed verdict kinds keep their
     meaning (the reason text is unchanged for every termination).

Deterministic — no model, no network, no server.
Run: python3 tests/acceptance/cc2decbb0976_subagent_done_frame_carries_the_verdict_error_not_the_raw_run_status.py
"""
import os
import re
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-doneframe-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_SUBAGENT_DIR"] = os.path.join(TMP, "subagents")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_GRAPH_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.agent import subagent as SA        # noqa: E402
from longrun.core import api_v02                # noqa: E402

SUB_SRC = open(os.path.join(REPO, "src", "longrun", "agent", "subagent.py"),
               encoding="utf-8").read()

# ---- A: the frame is built from `_verdict` (static) ------------------------
# 2027-01-01: `_verdict` gained a SECOND argument (`worktree`), so the exact
# one-argument text no longer matched while the contract — the done frame's
# verdict is COMPUTED from the run result (never the raw run status) — held.
# Assert the call with its result argument, tolerating the extra one.
check("A1 spawn computes the verdict from the run result",
      re.search(r"_v_ok, _v_err = _verdict\(entry\.get\(\"result\"\)", SUB_SRC)
      is not None)
check("A2 the done frame carries the verdict `ok` and `error`",
      re.search(r'_tagged\("subagent\.done",[^)]*ok=_v_ok, error=_v_err', SUB_SRC, re.S)
      is not None)
check("A3 the done frame still carries run_id + status (no regression)",
      re.search(r'_tagged\("subagent\.done", parent=parent_run_id, run_id=st\.id,',
                SUB_SRC) is not None
      and "status=status_txt" in SUB_SRC)

# ---- A': the verdict kinds keep their meaning ------------------------------
check("V1 completed -> ok", SA._verdict({"status": "done", "termination": "completed"}) == (True, ""))
check("V2 no_progress -> not ok, names the termination",
      SA._verdict({"status": "done", "termination": "no_progress"})
      == (False, "subagent truncated: termination=no_progress"))
check("V3 max_steps -> not ok, names the termination",
      SA._verdict({"status": "done", "termination": "max_steps"})
      == (False, "subagent truncated: termination=max_steps"))
check("V4 budget -> not ok",
      SA._verdict({"status": "done", "termination": "budget"})[0] is False)
check("V5 an error status is never ok", SA._verdict({"status": "error"})[0] is False)
check("V6 aborted is never ok", SA._verdict({"status": "aborted"})[0] is False)
check("V7 a child that says NOT DONE is a failure",
      SA._verdict({"status": "done", "termination": "completed",
                   "summary": "NOT DONE — budget exhausted"})[0] is False)

# ---- B: the REAL spawn emits that frame (behaviour) ------------------------
_check_cls = type("_St", (), {})


def _stub_new_run(goal, model=None, max_steps=6, script=None):
    st = _check_cls()
    st.id = "run_frame_%d" % (len(SA._running) + 1)
    st.status = "running"
    st.parent_run_id = None
    st.role = None
    st.tool_allow = None
    st.delegation = {}
    return st


def _probe(reply):
    """Spawn one child against a stubbed provider; return the done frame."""
    frames = []
    orig_new, orig_run = api_v02.new_run, api_v02.agent_run_v2
    api_v02.new_run = _stub_new_run
    api_v02.agent_run_v2 = lambda *a, **k: reply
    try:
        sp = SA.spawn("probe the done frame", on_event=lambda kind, **kw: frames.append((kind, kw)))
        SA.collect(sp.get("subagent_id"), timeout=10)
    finally:
        api_v02.new_run, api_v02.agent_run_v2 = orig_new, orig_run
        SA._running.clear()
    return next((kw for kind, kw in frames if kind == "subagent.done"), None)


_done_np = _probe({"status": "done", "termination": "no_progress",
                   "summary": "no progress: 'tool' repeated; concluding run", "trace": []})
check("B0 the done frame was emitted", _done_np is not None)
check("B1 a no_progress cut is NOT ok on the frame",
      _done_np is not None and _done_np.get("ok") is False,
      str(_done_np))
check("B2 the frame names WHY (the termination)",
      _done_np is not None and "no_progress" in str(_done_np.get("error") or ""),
      str(_done_np))
check("B3 the raw status is still carried for older readers",
      _done_np is not None and _done_np.get("status") == "done", str(_done_np))

_done_ok = _probe({"status": "done", "termination": "completed",
                   "summary": "DONE — delivered", "trace": []})
check("B4 a completed child is ok on the frame",
      _done_ok is not None and _done_ok.get("ok") is True, str(_done_ok))
check("B5 a completed child carries no error",
      _done_ok is not None and not _done_ok.get("error"), str(_done_ok))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
