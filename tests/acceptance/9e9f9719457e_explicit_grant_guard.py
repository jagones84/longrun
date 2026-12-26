#!/usr/bin/env python3
"""9e9f9719457e — the governance GUARDRAIL: an explicit exclusive-tool grant is surfaced.

Operator (recurring): *"why the test team shall exercise exclusive tools?"* — the
audit (`61f8ea98b8bc`) shows WHO holds the privilege; this pins that the harness also
SURFACES the one risky case at every diagnostics run: an EXPLICIT `allow_architect`
grant on a session that is NOT a top org leader (a plain chat or an ordinary member,
e.g. a verification agent). A top leader holds the privilege BY DEFAULT and needs no
grant, so an explicit grant on it is redundant, not a finding.

Contract pinned here:
  * no explicit grant → no governance issue;
  * an explicit grant on a MEMBER → exactly one actionable (`warning`) issue, code
    `governance.explicit_architect_grant`, naming the holder;
  * an explicit grant on a TOP leader → NOT flagged;
  * the audit row (`61f8ea98b8bc`) carries `top_leader`;
  * `diagnostics.collect()` runs the check (`("governance", governance_issues)`).

Deterministic: temp stores, no model, no server, no network.
Run: python3 tests/acceptance/9e9f9719457e_explicit_grant_guard.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1491-")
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
from longrun.core import diagnostics as D         # noqa: E402
from longrun.memory import stores                 # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


reg = AG.REGISTRY
from longrun.orchestrate import teams as _TMg  # noqa: E402
_tidg = _TMg.REGISTRY.create("Grant Guard Team")["team"]["id"]
boss = reg.designate("s-boss", name="Boss")["agent"]["id"]
rep = reg.designate("s-rep", name="Rep", reports_to=boss)["agent"]["id"]
_TMg.REGISTRY.add_member(_tidg, boss)  # J53: team-top membership + in-team report
_TMg.REGISTRY.add_member(_tidg, rep)
ver = reg.designate("s-ver", name="Verifier", reports_to=boss)["agent"]["id"]
for sid, title in (("s-boss", "Boss"), ("s-rep", "Rep"), ("s-ver", "Verifier")):
    stores.get_or_create_session(sid, title)


def _grant(sid, val):
    s = stores.load_session(sid)
    s["allow_architect"] = val
    stores.save_session(s)


# ---- A) no explicit grant → nothing surfaced --------------------------------
check("A1 no explicit grant → no governance issue", D.governance_issues() == [],
      D.governance_issues())

# ---- B) an explicit grant on a MEMBER is surfaced ---------------------------
_grant("s-ver", True)
iss = D.governance_issues()
check("B1 exactly one governance issue", len(iss) == 1, iss)
check("B2 its code is governance.explicit_architect_grant",
      iss and iss[0].get("code") == "governance.explicit_architect_grant",
      iss[0].get("code") if iss else None)
check("B3 it is actionable (severity=warning)",
      iss and iss[0].get("severity") == "warning", iss[0].get("severity") if iss else None)
check("B4 the holder is named in the message",
      iss and "Verifier" in iss[0].get("message", ""),
      (iss[0].get("message", "")[:120] if iss else ""))
_rows = {r["session"]: r for r in A.privileged_sessions()}
check("B5 the granted member is not a top leader on the audit row",
      (_rows.get("s-ver") or {}).get("top_leader") is False, _rows.get("s-ver"))

# ---- C) an explicit grant on a TOP leader is NOT flagged --------------------
_grant("s-ver", False)      # undo the member grant
_grant("s-boss", True)      # redundant: a top leader holds it by default
check("C1 an explicit grant on a top leader is not flagged", D.governance_issues() == [],
      D.governance_issues())
_rows = {r["session"]: r for r in A.privileged_sessions()}
check("C2 the audit row carries `top_leader`", "top_leader" in (_rows.get("s-boss") or {}),
      _rows.get("s-boss"))
check("C3 a top leader reads top_leader=True",
      (_rows.get("s-boss") or {}).get("top_leader") is True, _rows.get("s-boss"))

# ---- D) an explicit REVOKE clears it ---------------------------------------
_grant("s-boss", False)
check("D1 after revoking the top leader, nothing is flagged", D.governance_issues() == [])

# ---- E) the surfaces --------------------------------------------------------
_src = open(os.path.join(REPO, "src/longrun/core/diagnostics.py"), encoding="utf-8").read()
check("E1 diagnostics defines governance_issues", "def governance_issues(" in _src)
check("E2 collect() runs it", '("governance", governance_issues)' in _src)

print("\n%d/%d passed" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
