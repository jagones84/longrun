#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a routine with `run_in: "resident"` fires on its agent's OWN session.) — pins wording/structure/call-shape in orchestrate; drift reddens it with the behaviour intact
"""960d7b82e0c4 — a routine with `run_in: "resident"` fires on its agent's OWN session.

WHY (operator, 2027-01-01): the Janitor's rounds ran in the detached
per-routine shell `routine-R1` (W4) while the Janitor's own resident session
(`bfd5e48fdc50`, "Janitor (autofix)") sat empty — the operator opens the
Janitor and finds no history; the round log scatters across shells. The
operator ordered the rounds INTO the Janitor session itself. The mechanism is
a per-routine opt-in (`run_in: "resident"` on the routine record, set on R1
`autodebug-janitor` only): `_fire` resolves the agent's session and runs the
round there; the session turn lock serialises it behind a live turn (the
same lock jobs share — no steer, no parallel session), and NO handoff is
delivered (the session already holds the round). The W4 detached default is
untouched for every other routine (aed8dfba7702 still pins it).

Locked here:
  A the helper reads exactly one spelling (`resident`, case/space-tolerant);
  B a resident fire runs on the agent's resolved session, never `routine-<rid>`;
  C a resident fire delivers NO handoff (no self-handoff duplicate turn);
  D a TOMBSTONED resident id is re-admitted by the fire and the round still
    lands on it (the 2026-12-31 orphan class, cb66a1e39adc, on the new id);
  E the default fire is unchanged: detached `routine-<rid>` + one handoff.

Deterministic and offline: `_fire` is driven directly with run_agent and the
handoff delivery stubbed; the agent registry is a fake resolving to a fixed
resident session.
Run: python3 tests/acceptance/960d7b82e0c4_a_routine_with_run_in_resident_fires_on_its_agents_own_session_and_a_tombstoned_resident_id_is_re_admitted.py
"""
import io
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="longrun-960d-")
for _k in ("CONFIG_DIR", "DATA_DIR", "SESSIONS_DIR", "JOBS_FILE"):
    os.environ.setdefault("LONGRUN_" + _k, os.path.join(TMP, _k))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.orchestrate import routines  # noqa: E402
from longrun.memory import stores  # noqa: E402
from longrun.util import inbox as _inbox  # noqa: E402
from longrun.agent import agents as agents_mod  # noqa: E402

RESIDENT = "resident-sess-janitor"


class _FakeReg:
    def resolve(self, aid):
        return {"id": aid, "session": RESIDENT}


# ---- A: the helper ---------------------------------------------------------
check("A1 run_in resident is resident", routines.run_in_resident({"run_in": "resident"}) is True)
check("A2 spelling is case/space tolerant", routines.run_in_resident({"run_in": " Resident "}) is True)
check("A3 missing/other values stay detached",
      routines.run_in_resident({}) is False
      and routines.run_in_resident({"run_in": "detached"}) is False
      and routines.run_in_resident({"run_in": None}) is False)
check("A4 a non-dict record is detached", routines.run_in_resident("junk") is False)


def _drive(rec):
    runs, deliveries = [], []
    orig_run, orig_deliver, orig_reg = routines.run_agent, _inbox.deliver, agents_mod.REGISTRY
    routines.run_agent = lambda sid, aim, **k: (runs.append((sid, aim)) or "the round reply")
    _inbox.deliver = lambda sid, text, **k: (deliveries.append((sid, text, k.get("kind")))
                                             or {"ok": True, "mode": "handoff"})
    agents_mod.REGISTRY = _FakeReg()
    try:
        routines.REGISTRY._fire(rec)
    finally:
        routines.run_agent, _inbox.deliver, agents_mod.REGISTRY = orig_run, orig_deliver, orig_reg
    return runs, deliveries


# ---- B+C: the resident fire -------------------------------------------------
runs, deliveries = _drive({"id": "R1", "agent": "A8", "aim": "fix what broke",
                           "run_in": "resident"})
check("B1 the resident fire runs on the agent's own session",
      runs and runs[0][0] == RESIDENT, runs)
check("B2 it never touches the detached routine-<rid> shell",
      all(sid != "routine-R1" for sid, _ in runs), runs)
check("C1 no handoff is delivered for a resident round", deliveries == [], deliveries)

# ---- D: a tombstoned resident id is re-admitted ----------------------------
stores.DELETED_SESSIONS.add(RESIDENT)
runs, deliveries = _drive({"id": "R1", "agent": "A8", "aim": "fix what broke",
                           "run_in": "resident"})
check("D1 the fire re-admits the tombstoned resident id",
      RESIDENT not in stores.DELETED_SESSIONS)
check("D2 the round still lands on the resident session, not a random one",
      runs and runs[0][0] == RESIDENT, runs)

# ---- E: the default is untouched --------------------------------------------
runs, deliveries = _drive({"id": "R1", "agent": "A8", "aim": "fix what broke"})
check("E1 a routine without run_in still fires detached",
      runs and runs[0][0] == "routine-R1", runs)
check("E2 and still hands its result off to the origin session",
      len(deliveries) == 1 and deliveries[0][0] == RESIDENT
      and deliveries[0][2] == "handoff", deliveries)

# ---- source: the choice is made ahead of the run ----------------------------
_src = io.open(os.path.join(REPO, "src", "longrun", "orchestrate", "routines.py"),
               encoding="utf-8").read()
check("S1 _fire chooses run_sid via run_in_resident before run_agent",
      "resident = run_in_resident(r) and bool(origin)" in _src
      and _src.index("resident = run_in_resident(r)") < _src.index("reply = run_agent(run_sid"))

print("TOTAL %d/%d" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
