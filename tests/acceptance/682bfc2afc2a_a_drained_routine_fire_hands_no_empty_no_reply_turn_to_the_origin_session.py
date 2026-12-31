#!/usr/bin/env python3
"""682bfc2afc2a — a drained routine fire must NOT hand an empty "(no reply)" turn to the origin session.

WHY (autodebug 20261231-0409-bfd5e48fdc50, live 2026-12-31 04:03:55): the R1
janitor routine fired at 04:00, finished its round, merged it, and then the
harness started draining. `agent.py` returned the park stub (content "",
`meta.parked_by_shutdown`), so `run_agent` returned "". `_fire` built
`"[routine R1] (no reply)"` and `inbox.deliver` (idle origin -> real turn) woke
the ORIGIN session into a work turn on that content-free line — it re-ran
triage on a register the round had already closed and merged.

Locked here:
  A an empty reply delivers NOTHING and gives the cycle back (_reschedule);
  B a real reply still hands off exactly as before (no regression);
  C the source keeps the no-reply guard ahead of the handoff.

Deterministic and offline: `_fire` driven directly with run_agent + deliver
stubbed.
Run: python3 tests/acceptance/682bfc2afc2a_a_drained_routine_fire_hands_no_empty_no_reply_turn_to_the_origin_session.py
"""
import io
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="longrun-682b-")
for _k in ("CONFIG_DIR", "DATA_DIR", "SESSIONS_DIR", "JOBS_FILE"):
    os.environ.setdefault("LONGRUN_" + _k, os.path.join(TMP, _k))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.orchestrate import routines  # noqa: E402
from longrun.util import inbox as _inbox  # noqa: E402
from longrun.agent import agents as agents_mod  # noqa: E402


class _FakeReg:
    def resolve(self, aid):
        return {"id": aid, "session": "origin-sess"}


_orig_run, _orig_deliver = routines.run_agent, _inbox.deliver
_orig_resolve = agents_mod.REGISTRY.resolve


def _drive(reply):
    """Run one _fire with the detached run returning `reply`."""
    deliveries, resched = [], []
    routines.run_agent = lambda sid, aim, **k: reply
    _inbox.deliver = lambda sid, text, **k: (deliveries.append((sid, text, k.get("kind")))
                                             or {"ok": True, "mode": "handoff"})
    agents_mod.REGISTRY.resolve = _FakeReg().resolve
    _orig_rs = routines.REGISTRY._reschedule
    routines.REGISTRY._reschedule = lambda rid, ts: resched.append((rid, ts))
    try:
        routines.REGISTRY._fire({"id": "R9", "agent": "agent-x", "aim": "check the night round"})
    finally:
        routines.REGISTRY._reschedule = _orig_rs
        routines.run_agent, _inbox.deliver = _orig_run, _orig_deliver
        agents_mod.REGISTRY.resolve = _orig_resolve
    return deliveries, resched


# ---- A: an empty reply (a drain-parked turn) wakes nobody ---------------------
_d, _r = _drive("")
check("A1 an empty reply delivers NO handoff to the origin session", _d == [], _d)
check("A2 the cycle is given back (rescheduled, not counted as a run)",
      bool(_r) and _r[0][0] == "R9", _r)

_d2, _r2 = _drive("   \n")
check("A3 whitespace-only counts as no reply too", _d2 == [], _d2)

# ---- B: a real reply still hands off (no regression) --------------------------
_d3, _r3 = _drive("the routine reply")
check("B1 a real reply is still handed off to the origin session",
      bool(_d3) and _d3[0][0] == "origin-sess", _d3)
check("B2 the handoff stays a typed `handoff` naming the routine",
      bool(_d3) and _d3[0][2] == "handoff" and "routine R9" in _d3[0][1], _d3)
check("B3 the handoff carries the reply text",
      bool(_d3) and "the routine reply" in _d3[0][1], _d3)
check("B4 a real reply does NOT reschedule the cycle", _r3 == [], _r3)

# ---- C: the source contract --------------------------------------------------
with io.open(os.path.join(REPO, "src", "longrun", "orchestrate", "routines.py"),
             encoding="utf-8") as _f:
    _ROUT = _f.read()
_FIRE = _ROUT.split("def _fire(self", 1)[1].split("def run_now", 1)[0]
check("C1 the no-reply guard sits BEFORE the handoff delivery",
      "if not reply.strip():" in _FIRE
      and _FIRE.index("if not reply.strip():") < _FIRE.index("inbox_mod.deliver"),
      _FIRE[:200])
check("C2 the guard reschedules instead of delivering",
      "self._reschedule(rid" in _FIRE)
check("C3 the content-free '(no reply)' handoff body is gone",
      "(no reply)" not in _ROUT)

import shutil  # noqa: E402
shutil.rmtree(TMP, ignore_errors=True)
print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
