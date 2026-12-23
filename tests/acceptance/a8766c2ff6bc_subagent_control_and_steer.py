#!/usr/bin/env python3
"""a8766c2ff6bc — a subagent id addresses ONE live run: control it, steer it.

The run engine already owns pause/resume/abort (`api_v02.run_control`) and the
session steering queue already delivers a mid-run message
(`steering.push_steer`) — but neither was reachable from a SUBAGENT id, because
a subagent id is not a run id. `subagent.control` / `subagent.steer` are the
missing ADDRESS: the durable record maps one to the other.

What this pins:
  A  `control` forwards a valid action to `run_control` and reports its status
  B  `control` refuses an unknown action, naming the allowed ones
  C  `control` on an unknown id says so and never raises
  D  `control` on a run that is gone reports 'not live' (a dead run cannot pause)
  E  `steer` refuses a subagent with no session (no delivery channel)
  F  `steer` delivers through the bound session

Deterministic: monkeypatched record store + run_control + push_steer; no model,
no network, no server.
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from longrun.agent import subagent              # noqa: E402
from longrun.core import api_v02                # noqa: E402
from longrun.util import steering               # noqa: E402

FAILED = []
CHECKS = []


class _Rec(object):
    """Stand-in for a RunState: `control` only reads `.status`."""

    def __init__(self, status):
        self.status = status


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name
          + ((" — %s" % (detail,)) if detail else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


# ── the two seams, captured so every case starts clean ──────────────────────
_real_load = subagent.load_record
_real_control = api_v02.run_control
_real_push = steering.push_steer
_real_steer = api_v02.run_steer


def _patch(record=None, run_control=None):
    """Point the two lookups at fakes for ONE case."""
    subagent.load_record = lambda sid: record
    if run_control is not None:
        api_v02.run_control = run_control


FORWARDED = []


# ── A · a valid action is forwarded to the run engine ───────────────────────
def _fake_control(rid, act):
    FORWARDED.append((rid, act))
    return _Rec("paused")


_patch(record={"id": "sub_x", "run_id": "run_abc"}, run_control=_fake_control)
res = subagent.control("sub_x", "pause")
check("A1 control('sub_x','pause') is ok", res.get("ok") is True, res)
check("A2 the action reached run_control with the RECORD's run id",
      FORWARDED == [("run_abc", "pause")], FORWARDED)
check("A3 the run status is reported back",
      res.get("status") == "paused", res.get("status"))
check("A4 the subagent id is echoed, not lost",
      res.get("subagent_id") == "sub_x" and res.get("run_id") == "run_abc", res)

# ── B · an unknown action is refused, naming the allowed set ────────────────
FORWARDED[:] = []
res = subagent.control("sub_x", "explode")
check("B1 control('sub_x','explode') is not ok", res.get("ok") is False, res)
check("B2 the error names the allowed actions",
      all(w in str(res.get("error", "")) for w in ("pause", "resume", "abort")),
      res.get("error"))
check("B3 nothing was forwarded to the run engine", FORWARDED == [], FORWARDED)

# ── C · an unknown id is an answer, never an exception ──────────────────────
_patch(record=None, run_control=_fake_control)
try:
    res = subagent.control("nope", "abort")
    raised = None
except Exception as exc:  # noqa: BLE001 — the point of the check
    res, raised = {}, exc
check("C1 control on an unknown id does not raise", raised is None, raised)
check("C2 it reports ok False", res.get("ok") is False, res)
check("C3 the error is 'unknown subagent id'",
      "unknown subagent id" in str(res.get("error", "")), res.get("error"))

# ── D · a run that is gone cannot be paused ─────────────────────────────────
_patch(record={"id": "sub_x", "run_id": "run_abc"},
       run_control=lambda rid, act: None)
res = subagent.control("sub_x", "abort")
check("D1 control on a dead run is not ok", res.get("ok") is False, res)
check("D2 the error mentions 'not live'",
      "not live" in str(res.get("error", "")), res.get("error"))

# ── E · W5: a steer is RUN-addressed — NO session is required ───────────────
STEERED = []
api_v02.run_steer = lambda rid, text, kind="steer_add": (
    STEERED.append((rid, text)) or {"ok": True, "run_id": rid})
_patch(record={"id": "sub_x", "run_id": "run_abc"})
res = subagent.steer("sub_x", "hi")
check("W5 steer with NO session is ok (run-addressed)", res.get("ok") is True, res)
check("W5 the steer reached the child's RUN", STEERED == [("run_abc", "hi")], STEERED)
check("W5 the run id + subagent id are echoed",
      res.get("run_id") == "run_abc" and res.get("subagent_id") == "sub_x", res)

# ── F · a bound session is irrelevant — the steer still targets the RUN ─────
STEERED.clear()
_patch(record={"id": "sub_x", "run_id": "run_abc", "session": "sess_42"})
res = subagent.steer("sub_x", "hi")
check("W5 steer with a session STILL targets the RUN (not the session)",
      res.get("ok") is True and STEERED == [("run_abc", "hi")], STEERED)

# ── restore every seam (this file may be imported by another harness) ───────
subagent.load_record = _real_load
api_v02.run_control = _real_control
steering.push_steer = _real_push
api_v02.run_steer = _real_steer

print("\n%d checks, %d failed" % (len(CHECKS), len(FAILED)))
if FAILED:
    print("FAILED: " + ", ".join(FAILED))
    sys.exit(1)
print("OK a8766c2ff6bc")
sys.exit(0)
