#!/usr/bin/env python3
"""5043f387fba0 — team membership is restorable; a team-less org agent is LOUD.

Defect (autodebug 20261230-1434): A2 'Evolve Engineer 3' ended with teams=[]
while T6's description still named it. Membership lived ONLY in teams.json;
agent.create assigned a team only when `team` was passed; and
agents.REGISTRY.release() -> teams.REGISTRY.drop_agent() (also via
reconcile() for a missing session file) destroyed membership IRREVERSIBLY, so
a returning session re-designated with no team and nobody noticed.

Invariant pinned here:
  * the agent record remembers its intended team(s) (`intended_teams`);
  * release() leaves teams/jobs/routines (JAG-314/JAG-339) but records the
    intended teams in a tombstone keyed by session;
  * a later re-live designate() of the SAME session restores membership in
    teams that still exist (only a re-live designation recovers);
  * reference_integrity.audit flags a designated org agent (kind != "session",
    no kind=session birth records, no pinned system agents) that belongs to
    no team, as `teamless-org-agent` — LOUD, never silent.

Deterministic: temp data home, no model/network/server.
Run: python3 tests/acceptance/5043f387fba0_agent_team_membership_restorable_on_redesignation_and_teamless_org_agent_flagged.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
TMP = tempfile.mkdtemp(prefix="sf-team-member-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
os.environ["LONGRUN_TEAMS_FILE"] = os.path.join(TMP, "teams.json")
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(TMP, "jobs.json")
os.environ["LONGRUN_ROUTINES_FILE"] = os.path.join(TMP, "routines.json")
os.environ["LONGRUN_ROLES_DIR"] = os.path.join(TMP, "roles")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_OPTIMIZER"] = "0"
for _d in ("LONGRUN_SESSIONS_DIR", "LONGRUN_ROLES_DIR"):
    os.makedirs(os.environ[_d], exist_ok=True)
if SRC not in sys.path:
    sys.path.insert(0, SRC)

FAILED = []
CHECKS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" — %s" % (detail,)) if detail else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


from longrun.agent import agents as agents_mod  # noqa: E402
from longrun.orchestrate import teams as teams_mod  # noqa: E402
from longrun.harness.checks import reference_integrity as ri  # noqa: E402

REG = agents_mod.REGISTRY
TREG = teams_mod.REGISTRY

# --- setup: a team agent, member of a team ----------------------------------
mgr = REG.designate("s-mgr", name="Lead One", role="coordinator")["agent"]
TREG.create("Evolve")
team = TREG.list()["teams"][0]
tid = team["id"]

w = REG.designate("s-worker", name="Worker One", role="specialist",
                  reports_to=mgr["id"])["agent"]
wid = w["id"]
TREG.add_member(tid, wid)
TREG.add_member(tid, mgr["id"])
check("setup: worker is a member", wid in TREG.members_of(tid), TREG.members_of(tid))
check("setup: teams_for sees it", tid in REG.teams_for(wid), REG.teams_for(wid))

# --- A: release leaves the team (JAG-339) but remembers the intent ----------
rel = REG.release("s-worker")
check("A1 release reports the agent", rel.get("released") == wid, rel)
check("A2 release still leaves its teams (JAG-339)", wid not in TREG.members_of(tid),
      TREG.members_of(tid))
check("A3 agent record is gone after release", REG.get("s-worker") is None)

# --- B: a re-live designation of the same session restores membership -------
again = REG.designate("s-worker", name="Worker One", role="specialist",
                      reports_to=mgr["id"])
check("B1 re-designate succeeds", again.get("ok") is True, again)
aid2 = again["agent"]["id"]
check("B2 membership restored on re-designation", aid2 in TREG.members_of(tid),
      TREG.members_of(tid))
check("B3 teams_for reflects the restore", tid in REG.teams_for(aid2), REG.teams_for(aid2))
check("B4 restored agent remembers its intended teams",
      tid in (again["agent"].get("intended_teams") or []), again["agent"].get("intended_teams"))

# --- C: a DELETED agent must NOT come back into a team -----------------------
# A different session that happens to reuse the freed number is a NEW agent:
# it must not inherit the released session's membership.
other = REG.designate("s-other", name="Other One", role="specialist",
                      reports_to=mgr["id"])["agent"]
check("C1 a new session does not inherit membership",
      other["id"] not in TREG.members_of(tid), TREG.members_of(tid))
check("C2 a new session has no intended teams from the tombstone",
      not (other.get("intended_teams") or []), other.get("intended_teams"))

# --- D: explicit removal is intent too (remove_member updates the record) ---
TREG.remove_member(tid, aid2)
rec = REG.get("s-worker") or {}
check("D1 remove_member drops membership", aid2 not in TREG.members_of(tid),
      TREG.members_of(tid))
check("D2 remove_member also drops the intended team",
      tid not in (rec.get("intended_teams") or []), rec.get("intended_teams"))
REG.release("s-worker")
_again2 = REG.designate("s-worker", name="Worker One", role="specialist", reports_to=mgr["id"])
aid3 = _again2["agent"]["id"]
check("D3 after explicit removal, re-designation does NOT restore",
      aid3 not in TREG.members_of(tid), TREG.members_of(tid))

# --- F: set_members / team delete / deleted-team filtering / promotion ----
TREG.add_member(tid, aid3)
check("F0 add_member re-records intent", tid in (REG.get("s-worker") or {}).get("intended_teams") or [], REG.get("s-worker"))
TREG.set_members(tid, [mgr["id"]])
check("F1 set_members removal clears intent",
      tid not in ((REG.get("s-worker") or {}).get("intended_teams") or []), REG.get("s-worker"))
TREG.add_member(tid, aid3)
_tmp = TREG.create("TempTeam")["team"]
TREG.add_member(_tmp["id"], aid3)
TREG.delete(_tmp["id"])
check("F2 team delete clears intent",
      _tmp["id"] not in ((REG.get("s-worker") or {}).get("intended_teams") or []), REG.get("s-worker"))
_gone = TREG.create("GoneTeam")["team"]
TREG.add_member(_gone["id"], aid3)
REG.release("s-worker")
TREG.delete(_gone["id"])
_again3 = REG.designate("s-worker", name="Worker One", role="specialist", reports_to=mgr["id"])
aid4 = _again3["agent"]["id"]
check("F3 a deleted team is not restored (and intent pruned)",
      _gone["id"] not in (_again3["agent"].get("intended_teams") or [])
      and _gone["id"] not in TREG.teams_of(aid4), _again3["agent"].get("intended_teams"))
# session-kind birth record must not consume the tombstone; promotion restores
TREG.add_member(tid, aid4)
REG.release("s-worker")
_birth = REG.designate("s-worker", kind="session")
check("F4a birth record keeps the tombstone", _birth["agent"].get("kind") == "session", _birth)
_prom = REG.designate("s-worker", name="Worker One", role="specialist", reports_to=mgr["id"])
check("F4b promotion to org agent restores membership",
      _prom["agent"]["id"] in TREG.members_of(tid), TREG.members_of(tid))

# --- E: reference integrity flags a team-less org agent, LOUD ---------------
payload = {
    "agents": [
        {"id": "A1", "kind": "session"},                       # birth record: silent
        {"id": "AX", "kind": "session"},                       # pinned telegram: silent
        {"id": mgr["id"], "kind": "team", "reports_to": None},  # member below: silent
        {"id": "A99", "kind": "team", "reports_to": "A1"},      # org, no team: LOUD
        {"id": "A100"},                                         # no kind: silent (legacy)
    ],
    "jobs": [],
    "teams": [{"id": tid, "members": [mgr["id"]]}],
}
out = ri.audit(payload)
kinds = [f["kind"] for f in out["findings"]]
check("E1 team-less org agent is flagged", "teamless-org-agent" in kinds, out["findings"])
flagged = [f for f in out["findings"] if f["kind"] == "teamless-org-agent"]
check("E2 exactly the team-less org agent is flagged",
      len(flagged) == 1 and flagged[0]["ref"] == "A99", flagged)
check("E3 verdict is defects when one is flagged", out["verdict"] == "defects", out["verdict"])

clean = ri.audit({"agents": [{"id": "A1", "kind": "session"},
                             {"id": mgr["id"], "kind": "team"}],
                  "jobs": [], "teams": [{"id": tid, "members": [mgr["id"]]}]})
check("E4 a teamed org agent + birth records are clean",
      clean["verdict"] == "clean", clean["findings"])

# an agent whose intended team no longer exists is still flagged (loud, not silent)
gone = ri.audit({"agents": [{"id": "A77", "kind": "team",
                             "intended_teams": ["T999"]}],
                 "jobs": [], "teams": []})
check("E5 intended-but-gone team is still loud",
      any(f["kind"] == "teamless-org-agent" for f in gone["findings"]), gone["findings"])

print("\n%d/%d checks passed" % (len(CHECKS) - len(FAILED), len(CHECKS)))
if FAILED:
    print("FAILED: " + ", ".join(FAILED))
    sys.exit(1)
