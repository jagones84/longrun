#!/usr/bin/env python3
"""cb66a1e39adc — a routine fire re-admits its own session id (a tombstoned `routine-<rid>`).

WHY (autodebug 20261231-0430-bfd5e48fdc50, live 2026-12-31): `_fire` runs on the
documented dedicated session `routine-<rid>`. A bulk `delete-sessions` over the
No-team bucket tombstoned `routine-R1/R3/R4/R5`; `get_or_create_session` answers a
tombstoned id with a FRESH random session, so the 04:00 R1 fire ran as
`b247b3b3d702` — a brand-new teamless session that stranded the routine's own
state (a HITL card nobody could reach). The fire now re-admits its id, the same
way the residents do (`architect._ensure_resident_record`).

Locked here:
  A a tombstoned `routine-<rid>` is re-admitted by the fire (discarded + persisted),
  B the fire then runs on the DOCUMENTED id, not a random one,
  C the source carries the re-admit ahead of run_agent (no regression risk),
  D a store failure never kills the fire (fail-open guard).

Deterministic and offline: `_fire` driven directly with run_agent + deliver
stubbed; the tombstone set is the in-memory store set.
Run: python3 tests/acceptance/cb66a1e39adc_a_routine_fire_re_admits_its_own_session_id_so_a_tombstoned_routine_r_does_not_orphan_a_new_session.py
"""
import io
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="longrun-cb66-")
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


class _FakeReg:
    def resolve(self, aid):
        return {"id": aid, "session": "origin-sess"}


_orig_run, _orig_deliver = routines.run_agent, _inbox.deliver
_orig_resolve = agents_mod.REGISTRY.resolve
_orig_persist = stores.persist_tombstones

runs, deliveries, persisted = [], [], []
routines.run_agent = lambda sid, aim, **k: (runs.append((sid, aim)) or "the routine reply")
_inbox.deliver = lambda sid, text, **k: (deliveries.append((sid, text)) or {"ok": True})
agents_mod.REGISTRY.resolve = _FakeReg().resolve
stores.persist_tombstones = lambda: persisted.append(1)

with stores.deleted_lock:
    stores.DELETED_SESSIONS.add("routine-R7")
try:
    routines.REGISTRY._fire({"id": "R7", "agent": "agent-x", "aim": "night round"})
except Exception as exc:  # noqa: BLE001
    check("A0 _fire did not raise", False, exc)

check("A1 the tombstoned routine id is re-admitted (no longer deleted)",
      "routine-R7" not in stores.DELETED_SESSIONS)
check("A2 the un-tombstone is PERSISTED (survives a restart)", bool(persisted), persisted)
check("B1 the fire runs on the documented `routine-<rid>` session",
      bool(runs) and runs[0][0] == "routine-R7", runs)
check("B2 the reply is still handed off to the origin session",
      bool(deliveries) and deliveries[0][0] == "origin-sess", deliveries)

# ---- D: a store failure must not kill the fire --------------------------------
with stores.deleted_lock:
    stores.DELETED_SESSIONS.add("routine-R8")

def _boom():
    raise RuntimeError("store down")

stores.persist_tombstones = _boom
runs.clear()
deliveries.clear()
try:
    routines.REGISTRY._fire({"id": "R8", "agent": "agent-x", "aim": "night round"})
    _ok = True
except Exception as exc:  # noqa: BLE001
    _ok = False
check("D1 a persist failure never kills the fire (fail-open guard)",
      _ok and any(r[0] == "routine-R8" for r in runs), runs)

routines.run_agent, _inbox.deliver = _orig_run, _orig_deliver
agents_mod.REGISTRY.resolve = _orig_resolve
stores.persist_tombstones = _orig_persist

# ---- C: the source contract ----------------------------------------------------
with io.open(os.path.join(REPO, "src", "longrun", "orchestrate", "routines.py"),
             encoding="utf-8") as _f:
    _ROUT = _f.read()
_FIRE = _ROUT.split("def _fire(self", 1)[1].split("def run_now", 1)[0]
check("C1 the fire re-admits its session id BEFORE run_agent",
      "DELETED_SESSIONS.discard(run_sid)" in _FIRE
      and _FIRE.index("DELETED_SESSIONS.discard(run_sid)") < _FIRE.index("run_agent(run_sid"),
      "missing re-admit")
check("C2 the re-admit persists the tombstone list",
      "persist_tombstones()" in _FIRE)
check("C3 the re-admit is wrapped in a fail-open guard",
      "a store probe must never kill a fire" in _FIRE)

import shutil  # noqa: E402
shutil.rmtree(TMP, ignore_errors=True)
print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
