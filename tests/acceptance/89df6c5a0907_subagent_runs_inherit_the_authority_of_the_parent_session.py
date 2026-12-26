#!/usr/bin/env python3
"""89df6c5a0907 — subagent runs inherit the authority of the parent session

WHY: measured live 2026-12-11 (job J179, subagent `sub_305af412e7`). The child of
a TOP-LEADER session was denied `agentcall.read` and `delegate.status` with
exit 126 while its parent had just used both — the child's run id is `sub_…`,
which no session gate recognised. The child then reported a fabricated "0" and
the parent paid three extra rounds. A subagent runs its own transcript but UNDER
its parent's session, so every permission gate must read the PARENT's record
(its tool SCOPE stays clamped by `subagent.bind_authority`).

Locked here: sub_… resolves to its parent session, transitively; the exclusive
and delegation gates then behave exactly as for the parent; a subagent whose
parent has no privilege stays denied; a missing record fails closed.

Run: python3 tests/acceptance/89df6c5a0907_....py
"""
import json
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sub-authority-")
SUB_DIR = os.path.join(TMP, "subagents")
os.makedirs(SUB_DIR, exist_ok=True)
for k, v in {"LONGRUN_DATA_DIR": TMP,
             "LONGRUN_SESSIONS_DIR": os.path.join(TMP, "sessions"),
             "LONGRUN_AGENTS_FILE": os.path.join(TMP, "agents.json"),
             "LONGRUN_TEAMS_FILE": os.path.join(TMP, "teams.json"),
             "LONGRUN_SUBAGENT_DIR": SUB_DIR,
             "LONGRUN_DB": os.path.join(TMP, "events.db")}.items():
    os.environ[k] = v
os.makedirs(os.path.join(TMP, "sessions"), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.agent import agents as A  # noqa: E402
from longrun.agent import architect as ARCH  # noqa: E402
from longrun.core import server as S  # noqa: E402
from longrun.memory import stores  # noqa: E402
from longrun.orchestrate import teams as TM  # noqa: E402


def _record(sid, parent):
    with open(os.path.join(SUB_DIR, sid + ".json"), "w", encoding="utf-8") as f:
        json.dump({"id": sid, "parent": parent, "run_id": "run_" + sid,
                   "status": "done"}, f)


lead = A.REGISTRY.designate("lead_sess", name="Lead", role="orchestrator")["agent"]
worker = A.REGISTRY.designate("worker_sess", name="Worker", role="builder",
                              reports_to=lead["id"])["agent"]
# 2026-12-26 re-pin: the exclusive gate reads `is_team_top`, which needs the
# leader AND one of its reports to SHARE a team. Before this the org had no
# team, so the leader was never a team-top and the gate denied by design.
_tid = TM.REGISTRY.create("Lead Team")["team"]["id"]
TM.REGISTRY.add_member(_tid, lead["id"])
TM.REGISTRY.add_member(_tid, worker["id"])
S.get_or_create_session("lead_sess")
S.get_or_create_session("worker_sess")
plain = stores.get_or_create_session("plain_sess", "plain chat")

_record("sub_child1", "lead_sess")
_record("sub_grand1", "sub_child1")
_record("sub_plain1", "plain_sess")

# A1: resolution walks to the parent session (and through a nested child).
check("A1 sub_… resolves to its parent session, transitively",
      ARCH.authority_root("sub_child1") == "lead_sess"
      and ARCH.authority_root("sub_grand1") == "lead_sess",
      (ARCH.authority_root("sub_child1"), ARCH.authority_root("sub_grand1")))

# A2: the exclusive gate now answers for the CHILD exactly as for the leader.
check("A2 a leader's subagent passes the exclusive (session) gate",
      ARCH.session_has_access("sub_child1") is True
      and ARCH.session_has_access("sub_grand1") is True)

# A3: no free lunch — a plain chat's subagent stays denied.
check("A3 a plain session's subagent stays denied",
      ARCH.session_has_access("sub_plain1") is False)

# A4: a missing record fails closed, never widens.
check("A4 a missing subagent record fails closed",
      ARCH.authority_root("sub_ghost") == "sub_ghost"
      and ARCH.session_has_access("sub_ghost") is False)

# A5: the delegation scope is the LEADER's subtree, read through the child.
scope = ARCH.coordinator_scope("sub_child1")
check("A5 delegation scope resolves to the leader's subtree",
      scope is not None and worker["id"] in scope, scope)

# A6: the delegation gate (job.*) answers for the child like for the leader.
ok_c, why_c = ARCH.check_delegation("job.get", "sub_child1")
ok_p, why_p = ARCH.check_delegation("job.get", "lead_sess")
check("A6 delegation gate: child == parent", ok_c is True and ok_c == ok_p,
      (ok_c, why_c)[:2])

# A7: a non-subagent id is untouched.
check("A7 a normal session id passes through unchanged",
      ARCH.authority_root("lead_sess") == "lead_sess"
      and ARCH.authority_root("architect") == "architect")

# A8: the LIVE case — tool calls carry the child's RUN id (run_<hex>), not `sub_`.
#     The durable record names it; resolution must follow it to the parent.
_record("sub_runid", "lead_sess")
with open(os.path.join(SUB_DIR, "sub_runid.json"), "w", encoding="utf-8") as f:
    json.dump({"id": "sub_runid", "parent": "lead_sess", "run_id": "run_deadbeef",
               "status": "running"}, f)
check("A8 a child RUN id resolves through its record to the parent session",
      ARCH.authority_root("run_deadbeef") == "lead_sess"
      and ARCH.session_has_access("run_deadbeef") is True)

# A9: while the child is in flight the record may lag — the live authority map
#     answers first (`_AUTH[run_id] = {allow, parent}`).
from longrun.agent import subagent as SUB  # noqa: E402
SUB._AUTH["run_live01"] = {"allow": None, "parent": "lead_sess"}
check("A9 a live run id resolves from the in-memory authority map",
      ARCH.authority_root("run_live01") == "lead_sess"
      and ARCH.session_has_access("run_live01") is True)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
