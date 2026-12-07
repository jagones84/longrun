#!/usr/bin/env python3
"""61f8ea98b8bc — the privilege AUDIT: who may exercise the exclusive tools, and WHY.

Operator (recurring): *"why the test team shall exercise exclusive tools? you think
is correct and valuable?"* The design answer is NO — verification runs the SAME
public surfaces (UI / CLI / HTTP), unprivileged — but until now the operator could
GRANT the privilege and could not LIST who held it. This pins the one read that
answers it: `architect.privileged_sessions()` returns one row per holder with its
`source` (system | explicit | top-leader), so a privilege that should not be there
(a test/verification agent) is visible and can be revoked.

Contract pinned here:
  * the two SYSTEM sessions (`architect`, `telegram`) are always listed, `system`;
  * an explicit `allow_architect` is `explicit`; a plain ORG session with no decision
    is listed only when it is a TOP leader (>=1 report, no manager) — `top-leader`;
  * a MEMBER (has a manager) is NOT listed; an explicit revoke is NOT listed;
  * the row shape is {session, agent, name, role, source}; the list is sorted and
    never raises;
  * the surfaces carry it: `GET /api/architect/status` exposes `privileged`, and
    `forge.py architect access` (no argument) prints the audit.

Deterministic: temp stores, no model, no server, no network.
Run: python3 tests/acceptance/61f8ea98b8bc_access_audit.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1490-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
os.environ["LONGRUN_TEAMS_FILE"] = os.path.join(TMP, "teams.json")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_SUBAGENTS_CFG"] = os.path.join(TMP, "subagents.yaml")
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_GRAPH_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import agents as AG            # noqa: E402
from longrun.agent import architect as A          # noqa: E402
from longrun.memory import stores                 # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


reg = AG.REGISTRY
boss = reg.designate("s-boss", name="Boss")["agent"]["id"]
rep = reg.designate("s-rep", name="Rep", reports_to=boss)["agent"]["id"]
ver = reg.designate("s-ver", name="Verifier", reports_to=boss)["agent"]["id"]
ver2 = reg.designate("s-ver2", name="Verifier2", reports_to=boss)["agent"]["id"]
memb = reg.designate("s-memb", name="Member", reports_to=rep)["agent"]["id"]

for sid, title in (("s-boss", "Boss"), ("s-rep", "Rep"), ("s-memb", "Member"),
                   ("s-ver", "Verifier"), ("s-ver2", "Verifier2"), ("s-plain", "Plain")):
    stores.get_or_create_session(sid, title)


def _grant(sid, val):
    s = stores.load_session(sid)
    s["allow_architect"] = val
    stores.save_session(s)


_grant("s-ver", True)     # an explicit grant on a MEMBER (a test teammate)
_grant("s-ver2", False)   # an explicit REVOKE
_grant("s-plain", True)   # an explicit grant on a plain session (no org record)

out = A.privileged_sessions()
by = {e["session"]: e for e in out}

# ---- A) the shape -----------------------------------------------------------
check("A1 every row carries session/agent/name/role/source",
      all(set(("session", "agent", "name", "role", "source")) <= set(e) for e in out),
      out[:2])

# ---- B) the source of each holder -------------------------------------------
check("B1 a SYSTEM session is listed as `system`",
      by.get("architect", {}).get("source") == "system"
      and by.get("telegram", {}).get("source") == "system", by.get("architect"))
check("B2 a top leader with no decision is `top-leader`",
      by.get("s-boss", {}).get("source") == "top-leader", by.get("s-boss"))
check("B3 an explicit grant is `explicit`",
      by.get("s-ver", {}).get("source") == "explicit", by.get("s-ver"))
check("B4 a plain session with an explicit grant is `explicit`",
      by.get("s-plain", {}).get("source") == "explicit", by.get("s-plain"))

# ---- C) who is NOT privileged ----------------------------------------------
check("C1 a MEMBER (has a manager) is not listed", "s-memb" not in by)
check("C2 a member with no reports is not listed", "s-rep" not in by)
check("C3 an explicit REVOKE removes the holder", "s-ver2" not in by)

# ---- D) the agent identity is joined in -------------------------------------
check("D1 the holder's agent id/name ride the row",
      by.get("s-ver", {}).get("agent") == ver and by.get("s-ver", {}).get("name") == "Verifier",
      by.get("s-ver"))

# ---- E) the surfaces carry it -----------------------------------------------
_a = open(os.path.join(REPO, "src/longrun/agent/architect.py"), encoding="utf-8").read()
check("E1 architect.privileged_sessions exists",
      "def privileged_sessions(" in _a)
_v = open(os.path.join(REPO, "src/longrun/core/api_v02.py"), encoding="utf-8").read()
check("E2 /api/architect/status exposes `privileged`",
      '"privileged": _lra.privileged_sessions()' in _v)
_f = open(os.path.join(REPO, "src/longrun/core/forge.py"), encoding="utf-8").read()
check("E3 `architect access` with no argument prints the audit",
      "_route(\"api_architect_status\")" in _f and "\"privileged\": priv" in _f)

# ---- F) never raises, always a list ----------------------------------------
check("F1 the audit returns a list", isinstance(out, list))
check("F2 the list is sorted by (source, agent)",
      out == sorted(out, key=lambda e: (e["source"], str(e.get("agent") or e["session"]))))

print("\n%d/%d passed" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
