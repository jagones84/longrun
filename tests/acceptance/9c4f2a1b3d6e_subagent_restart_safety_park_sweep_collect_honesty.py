#!/usr/bin/env python3
"""9c4f2a1b3d6e — subagent restart safety: park on shutdown, boot sweep, honest collect

WHY (operator, 2026-12-14: "a restart killing the running agent shall not occur
… robust and 100% reliable for any type of restart from anywhere"):
`restart._drain_and_exit` waits for the in-flight set to empty, but a HEADLESS
run (`agent_run_v2` — every subagent child, architect run, job) never registers
in it, and its `checkpoint()` honours only pause/abort. The documented defect
shape (JAG-533 record comments + the restart.py docstring's unbounded-drain
fix): a child still stepping while the drain waits is taken by the exit, its
durable record stays "running" forever, and the parent's `collect()` then
answers "not found" for work that had actually started — a Session Job
dependency reads a phantom absence.

The contract pinned here (A–E):
  A  `checkpoint()` parks a run at the NEXT step boundary when
     `shutdown.requested()` — the run ends `termination="parked"`, status
     "done", its finish action never runs. A control run with no shutdown
     still completes (the gate is not a permanent park).
  B  `agent_run_v2` brackets itself in `inflight` (begin at start, end on
     park), so the drain's `wait_idle` actually sees headless work.
  C  a boot sweep `subagent.reconcile_orphans()` flips durable records left
     "running" by a dead process to "interrupted", and httpapi's boot calls it.
  D  `collect()` is HONEST about a child whose run died mid-flight: a
     "running"/"interrupted" durable record returns a structured `ok: False`
     result naming the interruption — never "not found" — and `_verdict`
     never calls a parked child "truncated".
  E  a shutdown park is NOT an abort: the owning session's steering flag
     stays untouched (`is_aborted` False), so the resumed turn is never
     treated as operator-stopped.

Deterministic: no model, no network, no server — scripted runs and
seam-patched `shutdown`/`inflight`. It FAILS on the pre-fix code (A completes
instead of parking; B never brackets; C has no sweep; D answers "not found").

Run: python3 tests/acceptance/9c4f2a1b3d6e_subagent_restart_safety_park_sweep_collect_honesty.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import api_v02 as API            # noqa: E402
from longrun.core import shutdown as shutdown_mod  # noqa: E402
from longrun.core import inflight                  # noqa: E402
from longrun.agent import subagent                 # noqa: E402
from longrun.util import steering                  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# Isolate this test's durable subagent records from the real data dir.
_tmp = tempfile.mkdtemp(prefix="subagent-restart-safety-")
subagent.SUBAGENT_DIR = os.path.join(_tmp, "subagents")
subagent._running.clear()

# --- A + B + E: a run parks at the next step boundary when shutdown is requested
_recd = []
_orig_begin, _orig_end = inflight.begin, inflight.end
inflight.begin = lambda *a, **k: _recd.append(("begin", a))
inflight.end = lambda *a, **k: _recd.append(("end", a))
_orig_req = shutdown_mod.requested
shutdown_mod.requested = lambda: True
try:
    res = API.agent_run_v2("park me on shutdown", max_steps=3,
                           session="park-sess",
                           script=[{"action": "note", "detail": "one"},
                                   {"action": "finish", "summary": "ran anyway"}])
finally:
    shutdown_mod.requested = _orig_req
    inflight.begin, inflight.end = _orig_begin, _orig_end

check("A1 a shutdown-requested run ends termination='parked'",
      res.get("termination") == "parked", res.get("termination"))
check("A2 the parked run ends cleanly (status done, NOT aborted/error)",
      res.get("status") == "done", res.get("status"))
check("A3 the parked run never reached its finish action",
      "ran anyway" not in str(res.get("summary") or ""), res.get("summary"))
check("A4 the park summary says why (shutdown/restart)",
      "park" in str(res.get("summary") or "").lower()
      and ("shutdown" in str(res.get("summary") or "").lower()
           or "restart" in str(res.get("summary") or "").lower()),
      res.get("summary"))
check("E1 a shutdown park does NOT set the session's abort flag",
      not steering.is_aborted("park-sess"))
check("B1 the run bracketed itself in inflight (begin seen)",
      any(r[0] == "begin" for r in _recd), _recd)
check("B2 the park released the inflight bracket (end seen)",
      any(r[0] == "end" for r in _recd), _recd)

# A0 — control: with no shutdown the SAME loop completes (the gate is not a
# permanent park and did not wedge the loop for later runs).
_orig_req = shutdown_mod.requested
shutdown_mod.requested = lambda: False
try:
    res0 = API.agent_run_v2("no shutdown, run to the end", max_steps=3,
                            script=[{"action": "finish",
                                     "summary": "completed fine"}])
finally:
    shutdown_mod.requested = _orig_req
check("A0 control: without shutdown the run completes normally",
      res0.get("termination") == "completed"
      and res0.get("summary") == "completed fine",
      (res0.get("termination"), res0.get("summary")))

# --- C: the boot sweep flips records orphaned by a dead process
subagent._persist({"id": "sub_dead1", "run_id": "run_dead1", "goal": "g",
                   "parent": "run_parent1", "status": "running", "created": 1})
_reconcile = getattr(subagent, "reconcile_orphans", None)
_rep = _reconcile() if callable(_reconcile) else None
check("C1 subagent.reconcile_orphans exists and reports the orphan",
      bool(_rep) and "sub_dead1" in str(_rep), _rep)
_rec1 = subagent.load_record("sub_dead1") or {}
check("C2 the orphaned record now reads 'interrupted'",
      _rec1.get("status") == "interrupted", _rec1.get("status"))

# --- D: collect() is honest about a child whose run died mid-flight
# 2026-12-31: collect() now RE-ENTERS a resumable child through resume()
# (7f3a9c1d2e4b) — so D pins the fall-through: a REFUSED resume must still
# answer honestly from disk, never "not found".
subagent._running.clear()
subagent._persist({"id": "sub_dead2", "run_id": "run_dead2", "goal": "g",
                   "parent": "run_parent2", "status": "running", "created": 1})
_orig_resume_d = subagent.resume
subagent.resume = lambda *a, **k: {"subagent_id": None, "run_id": None,
                                   "error": "resume refused (D stub)"}
try:
    _got = subagent.collect("sub_dead2")
finally:
    subagent.resume = _orig_resume_d
check("D1 collect() answers for a dead child instead of 'not found'",
      _got.get("from_disk") is True
      and "not found" not in str(_got.get("error") or ""), _got.get("error"))
check("D2 the answer is a structured failure naming the interruption",
      _got.get("ok") is False
      and ("interrupt" in str(_got.get("error") or "").lower()
           or "restart" in str(_got.get("error") or "").lower()),
      _got.get("error"))
_vok, _verr = subagent._verdict({"status": "done", "termination": "parked"})
check("D3 _verdict calls a parked child interrupted, never 'truncated'",
      _vok is False
      and ("interrupt" in _verr.lower() or "restart" in _verr.lower()),
      _verr)

# --- C wiring: the boot path must call the sweep
with open(os.path.join(REPO, "src", "longrun", "core", "httpapi.py"),
          encoding="utf-8") as _fh:
    _http = _fh.read()
check("C3 httpapi boot calls the subagent reconcile sweep",
      "reconcile_orphans" in _http)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
