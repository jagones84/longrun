#!/usr/bin/env python3
"""3dbf35d7cf97 — registry ids reuse the lowest free number after a delete
(jobs, routines, teams) like agents.

Operator 2026-12-27: *"why does the job numbering increase even if the old one
is deleted? That number shall follow the same rules as agents, tasks, and other
numbered objects that will not increase indefinitely if old ones disappear."*

Before: `jobs.create` / `routines.create` / `teams.create` all did `seq += 1`,
so a freed number was never handed back — measured on the live job store:
`seq` 170 for 49 records, 121 holes (delete J2 and the next job is J171).
Agents already reused via `_free_number`. Now ONE helper (`fswrite.free_number`,
the shared home next to `retract_seq`) mints the LOWEST free number for all
four registries.

Contract:
  - a deleted MIDDLE number is reused by the next create;
  - a deleted TOP number is reused;
  - wiping all records restarts at 1 (agents: A2 — A1 is the supervisor);
  - `reserved` (agent A1/A8, the `AX` literal) is never handed out.

Deterministic: temp registry files, no server, no model, no network.
Run: python3 tests/acceptance/3dbf35d7cf97_registry_ids_reuse_lowest_free_number.py
"""
import os
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="sf-reuse-")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "ROLES_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(TMP, "jobs.json")
os.environ["LONGRUN_ROUTINES_FILE"] = os.path.join(TMP, "routines.json")
os.environ["LONGRUN_TEAMS_FILE"] = os.path.join(TMP, "teams.json")
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.util import fswrite as FW  # noqa: E402
from longrun.agent import agents as AG  # noqa: E402
from longrun.orchestrate import jobs as JO  # noqa: E402
from longrun.orchestrate import routines as RO  # noqa: E402
from longrun.orchestrate import teams as TE  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# ---- helper unit ------------------------------------------------------------
d = {"jobs": {"J1": {"id": "J1", "n": 1}, "J3": {"id": "J3", "n": 3}}, "seq": 3}
check("U1 free_number fills the hole J2", FW.free_number(d, "jobs") == 2,
      FW.free_number(d, "jobs"))
check("U2 an empty registry starts at 1", FW.free_number({"jobs": {}}, "jobs") == 1)
check("U3 reserved ints are skipped, the AX literal is ignored",
      FW.free_number({"a": {}}, "a", reserved=[1, "AX"]) == 2,
      FW.free_number({"a": {}}, "a", reserved=[1, "AX"]))
check("U4 exclude skips the caller's own record",
      FW.free_number({"a": {"k": {"n": 1}}}, "a", exclude="k") == 1)
check("U5 a non-int n reads as 0 and is ignored",
      FW.free_number({"a": {"k": {"n": "x"}}}, "a") == 1)

# ---- agents keep their own rule (A1 reserved) -------------------------------
a = AG.REGISTRY.designate("reuse-w", name="Reuse-W")["agent"]["id"]
check("A1 agents still start at A2 (A1 is the supervisor's)", a == "A2", a)

# ---- jobs: the operator's exact complaint -----------------------------------
j1 = JO.JOBS.create("alpha", agents=[a])["job"]["id"]
j2 = JO.JOBS.create("beta", agents=[a])["job"]["id"]
j3 = JO.JOBS.create("gamma", agents=[a])["job"]["id"]
check("J1 three jobs mint J1..J3", (j1, j2, j3) == ("J1", "J2", "J3"), (j1, j2, j3))
JO.JOBS.delete(j2)                                        # a MIDDLE hole
jm = JO.JOBS.create("delta", agents=[a])["job"]["id"]
check("J2 deleting a MIDDLE job reuses its number (J2), not J4", jm == "J2", jm)
for jid in (j1, j3, jm):                                  # wipe everything
    JO.JOBS.delete(jid)
# a contiguous block with ONLY the top missing isolates top-reuse
x1 = JO.JOBS.create("one", agents=[a])["job"]["id"]
x2 = JO.JOBS.create("two", agents=[a])["job"]["id"]
x3 = JO.JOBS.create("three", agents=[a])["job"]["id"]
JO.JOBS.delete(x3)
xt = JO.JOBS.create("four", agents=[a])["job"]["id"]
check("J3 deleting the TOP job reuses its number (J3)", xt == "J3", xt)
for jid in (x1, x2, xt):
    JO.JOBS.delete(jid)
jw = JO.JOBS.create("zeta", agents=[a])["job"]["id"]
check("J4 wiping all jobs restarts at J1", jw == "J1", jw)
JO.JOBS.delete(jw)

# ---- routines: same contract ------------------------------------------------
r1 = RO.REGISTRY.create(a, "ra", 60)["routine"]["id"]
r2 = RO.REGISTRY.create(a, "rb", 60)["routine"]["id"]
r3 = RO.REGISTRY.create(a, "rc", 60)["routine"]["id"]
RO.REGISTRY.delete(r2)
rm = RO.REGISTRY.create(a, "rd", 60)["routine"]["id"]
check("R1 a deleted MIDDLE routine number is reused", rm == r2, (r1, r2, r3, rm))
for rid in (r1, r3, rm):
    RO.REGISTRY.delete(rid)

# ---- teams: same contract ---------------------------------------------------
t1 = TE.REGISTRY.create("Reuse-T1")["team"]["id"]
t2 = TE.REGISTRY.create("Reuse-T2")["team"]["id"]
t3 = TE.REGISTRY.create("Reuse-T3")["team"]["id"]
TE.REGISTRY.delete(t2)
tm = TE.REGISTRY.create("Reuse-T4")["team"]["id"]
check("T1 a deleted MIDDLE team number is reused", tm == t2, (t1, t2, t3, tm))
for tid in (t1, t3, tm):
    TE.REGISTRY.delete(tid)

AG.REGISTRY.release("reuse-w")

print("---")
ok = sum(RESULTS)
print("\n3dbf35d7cf97: %d/%d PASS" % (ok, len(RESULTS)))
sys.exit(0 if ok == len(RESULTS) else 1)
