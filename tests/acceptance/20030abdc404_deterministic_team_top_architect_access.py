#!/usr/bin/env python3
"""20030abdc404 — deterministic team-top -> Architect access.

WHY: `is_top` (reports_to empty) and `_is_top_leader` (no manager AND has
reports) diverged, so A3 — boss of T6 with 5 reports but reports_to=A1 — could
not address the Architect (exit 126). One predicate, derived from the live org
graph at check time: has >=1 direct report AND no manager sharing a team
(overlay boss in same team disqualifies; Architect/outside manager does not).
Explicit `allow_architect` bool still wins. Cycle members are never top.

Deterministic: temp stores, no server, no model, no network.
Run: python3 tests/acceptance/20030abdc404_deterministic_team_top_architect_access.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="teamtop-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
os.environ["LONGRUN_TEAMS_FILE"] = os.path.join(TMP, "teams.json")
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(TMP, "jobs.json")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_GRAPH_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import agents as AG          # noqa: E402
from longrun.agent import architect as LRA     # noqa: E402
from longrun.orchestrate import teams as TM    # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


reg = AG.REGISTRY
treg = TM.REGISTRY


def mk(sid, name, reports_to=None):
    r = reg.designate(sid, name=name, reports_to=reports_to)
    assert r.get("ok"), r
    return r["agent"]["id"]


def team(name, members):
    r = treg.create(name)
    assert r.get("ok"), r
    tid = r["team"]["id"]
    for m in members:
        assert treg.add_member(tid, m).get("ok")
    return tid


# ---- T2 first: a root with no reports never qualifies (EV-30 guard) -------
SOLO = mk("s-solo", "Solo")
check("T2 root with no reports cannot (is_team_top)",
      getattr(reg, "is_team_top", lambda r: None)(SOLO) is False)
check("T2b root with no reports cannot (access_from_record)",
      LRA.access_from_record({"id": "s-solo"}) is False)

# ---- T1: first report added -> boss gains access (SET) --------------------
BOSS = mk("s-boss", "Boss")
check("T1a boss before first report cannot", reg.is_team_top(BOSS) is False
      if hasattr(reg, "is_team_top") else False)
W1 = mk("s-w1", "Worker1", reports_to="s-boss")
T1 = team("TeamTopOne", [BOSS, W1])
check("T1 boss root + first report -> team-top", reg.is_team_top(BOSS) is True)
check("T1b access_from_record grants boss", LRA.access_from_record({"id": "s-boss"}) is True)
check("T1c leaf worker cannot", reg.is_team_top(W1) is False
      and LRA.access_from_record({"id": "s-w1"}) is False)

# ---- T3: multiple roots in same team, each with reports -> all can --------
BOSS2 = mk("s-boss2", "Boss2")
W2 = mk("s-w2", "Worker2", reports_to="s-boss2")
treg.add_member(T1, BOSS2); treg.add_member(T1, W2)
check("T3 second forest root in same team also top",
      reg.is_team_top(BOSS) is True and reg.is_team_top(BOSS2) is True)

# ---- T4: intermediate (manager in same team) -> cannot --------------------
LEAD = mk("s-lead", "Lead")
MGR = mk("s-mgr", "Manager", reports_to="s-lead")
W3 = mk("s-w3", "Worker3", reports_to="s-mgr")
T2 = team("TeamTopTwo", [LEAD, MGR, W3])
check("T4 lead (root, has report) is top", reg.is_team_top(LEAD) is True)
check("T4b intermediate manager with reports is NOT top",
      reg.is_team_top(MGR) is False
      and LRA.access_from_record({"id": "s-mgr"}) is False)

# ---- T5/T6: overlay boss insertion / removal ------------------------------
OVER = mk("s-over", "Overlay")
treg.add_member(T1, OVER)
r = reg.designate("s-boss", reports_to="s-over")
assert r.get("ok"), r
check("T5 overlay boss in same team -> loses access automatically",
      reg.is_team_top(BOSS) is False
      and LRA.access_from_record({"id": "s-boss"}) is False)
r = reg.designate("s-boss", reports_to="architect")
assert r.get("ok"), r
check("T6 overlay removed (reports_to=Architect) -> regains access",
      reg.is_team_top(BOSS) is True
      and LRA.access_from_record({"id": "s-boss"}) is True)

# ---- T7: boss reports_to=Architect A1 (the A3/T6 case) --------------------
BOSS3 = mk("s-boss3", "Boss3", reports_to="architect")
W4 = mk("s-w4", "Worker4", reports_to="s-boss3")
team("TeamTopThree", [BOSS3, W4])
check("T7 boss reporting to Architect is still team-top",
      reg.is_team_top(BOSS3) is True
      and LRA.access_from_record({"id": "s-boss3"}) is True)

# ---- T8: explicit allow_architect wins both ways --------------------------
check("T8a explicit False revokes a team-top",
      LRA.access_from_record({"id": "s-boss3", "allow_architect": False}) is False)
check("T8b explicit True grants an intermediate",
      LRA.access_from_record({"id": "s-mgr", "allow_architect": True}) is True)

# ---- T9: malformed cycle -> terminates, members not top -------------------
import json as _json  # noqa: E402
_p = os.path.join(TMP, "agents.json")
# build the cycle directly in the store (designate refuses cycles by design)
CA = mk("s-cyc-a", "CycA"); CB = mk("s-cyc-b", "CycB")
team("TeamTopCycle", [CA, CB])
with open(_p) as _fh:
    _d = _json.load(_fh)
_d["agents"]["s-cyc-a"]["reports_to"] = CB
_d["agents"]["s-cyc-b"]["reports_to"] = CA
with open(_p, "w") as _fh:
    _json.dump(_d, _fh)
try:
    _ra = reg.is_team_top(CA); _rb = reg.is_team_top(CB)
except Exception as e:  # noqa: BLE001
    _ra = _rb = "raised:%r" % e
check("T9 malformed cycle terminates, members not top", _ra is False and _rb is False, (_ra, _rb))

# ---- T10: membership removal -> loses access for that team ----------------
BOSS4 = mk("s-boss4", "Boss4")
W5 = mk("s-w5", "Worker5", reports_to="s-boss4")
T4 = team("TeamTopFour", [BOSS4, W5])
check("T10a member boss with report is top", reg.is_team_top(BOSS4) is True)
treg.remove_member(T4, BOSS4)
check("T10b after removal from its only team -> not team-top",
      reg.is_team_top(BOSS4) is False)
# still top of a team it remains in (report must share the qualifying team)
treg.add_member(T2, BOSS4); treg.add_member(T2, W5)
check("T10c member of another team again -> top for that team",
      reg.is_team_top(BOSS4) is True)

# ---- T11: cross-team-only report does not qualify (review) ----------------
XB = mk("s-xboss", "XBoss")
XW = mk("s-xw", "XWorker", reports_to="s-xboss")
TX1 = team("TeamTopX1", [XB])
team("TeamTopX2", [XW])
check("T11a boss whose only report is in another team is NOT top",
      reg.is_team_top(XB) is False)
treg.add_member(TX1, XW)
check("T11b same-team report added -> top", reg.is_team_top(XB) is True)

# ---- T12: dangling manager fails closed (review) --------------------------
DB = mk("s-db", "DangleBoss")
DW = mk("s-dw", "DangleWorker", reports_to="s-db")
team("TeamTopDangle", [DB, DW])
with open(_p) as _fh:
    _d = _json.load(_fh)
_d["agents"]["s-db"]["reports_to"] = "s-ghost-nonexistent"
with open(_p, "w") as _fh:
    _json.dump(_d, _fh)
check("T12 dangling manager -> not team-top (fail closed)",
      reg.is_team_top(DB) is False)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
