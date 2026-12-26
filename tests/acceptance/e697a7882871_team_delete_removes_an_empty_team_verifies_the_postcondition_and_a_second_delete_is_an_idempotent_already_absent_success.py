#!/usr/bin/env python3
"""e697a7882871 — team.delete actually deletes, verifies, and is idempotent.

WHY (operator, 2026-12-26): the Architect session circled ~1h around
deleting two EMPTY teams (T1, T5) without ever landing the calls; when
the calls finally executed (13:23/13:24Z) they worked — the delete path
itself was sound but had NO postcondition and NO idempotency semantics:
a delete that did not take would have reported success, and deleting an
already-absent team returned a not-found FAILURE, indistinguishable from
"never existed" — exactly the shape an agent loops against.

Contract (architect `_team_delete`, spec: prompts.py ENGINEERING_POLICY —
a destructive operation verifies its postcondition; an already-absent
target is a reported success):
  A  an empty team is created, deleted, and GONE on a fresh registry load.
  B  deleting it AGAIN is a success with `already_absent: true` (the goal
     state), never an error.
  C  a NON-empty team delete follows the designed contract: the team is
     removed and its members are KEPT (returned as `members_kept`).
  D  a garbage/absent ref is the same idempotent success, no exception.

Deterministic: temp teams file, no network, no service.
Run: python3 tests/acceptance/e697a7882871_*.py
"""
import atexit
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="lr-teamdel-")
atexit.register(lambda: shutil.rmtree(TMP, ignore_errors=True))
os.environ["LONGRUN_TEAMS_FILE"] = os.path.join(TMP, "teams.json")
os.environ["LONGRUN_OFFLINE"] = "1"
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.orchestrate import teams as teams_mod  # noqa: E402
from longrun.agent import architect  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + (((" :: %s" % (detail,)) if detail else "")))


REG = teams_mod.REGISTRY

# ---- A: empty team — create, delete, gone ------------------------------------
t = REG.create("Pin Empty Squad")["team"]
tid = t["id"]
check("A0 the empty team exists before the delete", REG.get(tid) is not None)
res = architect._team_delete({"team": tid})
check("A1 delete reports ok", res.get("ok") is True, "res=%s" % (res,))
check("A2 the team is GONE on a fresh registry load", REG.get(tid) is None)
check("A3 the result names the deleted team", res.get("deleted") == tid,
      "res=%s" % (res,))

# ---- B: second delete — idempotent success ------------------------------------
res2 = architect._team_delete({"team": tid})
check("B1 re-delete is a SUCCESS, not a failure", res2.get("ok") is True,
      "res=%s" % (res2,))
check("B2 it is reported as already_absent", res2.get("already_absent") is True,
      "res=%s" % (res2,))

# ---- C: non-empty team — members kept, team gone ------------------------------
t2 = REG.create("Pin Busy Squad")["team"]
REG.add_member(t2["id"], "A999")
res3 = architect._team_delete({"team": t2["id"]})
check("C1 non-empty delete reports ok", res3.get("ok") is True, "res=%s" % (res3,))
check("C2 the team is gone", REG.get(t2["id"]) is None)
check("C3 the members are KEPT and named", res3.get("members_kept") == ["A999"],
      "res=%s" % (res3,))

# ---- D: garbage ref — same idempotent success ---------------------------------
res4 = architect._team_delete({"team": "T-garbage-404"})
check("D1 an absent ref is already_absent success, no exception",
      res4.get("ok") is True and res4.get("already_absent") is True,
      "res=%s" % (res4,))

npass = sum(1 for r in RESULTS if r)
print("\n%d/%d checks passed" % (npass, len(RESULTS)))
sys.exit(0 if npass == len(RESULTS) else 1)
