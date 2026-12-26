#!/usr/bin/env python3
"""dd480e9b20bb — messaging and context belong to the same reporting line as jobs.

The `job.*` doors now obey ALL · SUBTREE · NOTHING (f8537e9a2012). Two session doors did
not: `sessions.send` could hand a message to ANY session — and an idle peer
starts a real turn, i.e. work with no job and no check — and `sessions.read`
could open ANY transcript. The Architect was also refused when it tried to
reset a team's chat, though it is the operator's own hand.

Rule pinned here:
  same TEAM  free (siblings included) — a message is not a job;
  line       a manager and its reports, both directions;
  Architect  ONLY a team's top leader (an agent with no manager; a team may have
             more than one);
  else       refused (exit 126) — a grant does NOT widen any of it;
  the Architect itself and a caller with no org record (the operator's own chat)
  are unrestricted.

Deterministic: temp stores, no server, no model, no network, no delivery.
Run: python3 tests/acceptance/dd480e9b20bb_session_scope.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v954-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(TMP, "jobs.json")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_GRAPH_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import agents as AG           # noqa: E402
from longrun.agent import architect as LRA      # noqa: E402
from longrun.memory import stores as STORES      # noqa: E402
from longrun.tools import tools as T             # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


reg = AG.REGISTRY
from longrun.orchestrate import teams as _TM0  # noqa: E402
_T0 = _TM0.REGISTRY.create("Scope Lead Team")["team"]["id"]
LEAD = reg.designate("s-lead", name="Lead")["agent"]["id"]
_TM0.REGISTRY.add_member(_T0, LEAD)  # J53: team-top requires team membership
SUB = reg.designate("s-sub", name="Sub", reports_to="s-lead")["agent"]["id"]
_TM0.REGISTRY.add_member(_T0, SUB)  # J53: in-team report for the lead
WORKER = reg.designate("s-worker", name="Worker", reports_to="s-sub")["agent"]["id"]
OUTSIDE = reg.designate("s-outside", name="Outsider")["agent"]["id"]
GRANTED = reg.designate("s-granted", name="Granted")["agent"]["id"]
_TM0.REGISTRY.add_member(_T0, GRANTED)  # J53: second team-top needs membership too
GSUB = reg.designate("s-granted-sub", name="Granted Sub", reports_to="s-granted")["agent"]["id"]
_TM0.REGISTRY.add_member(_T0, GSUB)  # J53: in-team report for the granted lead
for _sid in ("s-lead", "s-sub", "s-worker", "s-outside", "s-granted", "s-plain"):
    STORES.get_or_create_session(_sid)
LRA.set_session_access("s-granted", True)

# ---- A) the predicate: down, up, never sideways ---------------------------
check("A1 a lead reaches its direct report and its grandchild",
      T._may_message("s-lead", "s-sub")[0] is True
      and T._may_message("s-lead", "s-worker")[0] is True)
check("A2 a worker reaches its manager (report UP the line)",
      T._may_message("s-worker", "s-sub")[0] is True
      and T._may_message("s-worker", "s-lead")[0] is True)
check("A3 two unrelated agents cannot reach each other",
      T._may_message("s-sub", "s-outside")[0] is False
      and T._may_message("s-outside", "s-lead")[0] is False)
check("A4 a GRANT does not widen messaging",
      T._may_message("s-granted", "s-outside")[0] is False)
check("A5 an agent cannot open a session that is not in the org",
      T._may_message("s-lead", "s-plain")[0] is False)
check("A6 the Architect and the operator's own chat are unrestricted",
      T._may_message("architect", "s-outside")[0] is True
      and T._may_message("architect_1", "s-outside")[0] is True
      and T._may_message("", "s-outside")[0] is True
      and T._may_message("operator-chat", "s-outside")[0] is True)
check("A7 a session cannot message itself through the tool",
      T._may_message("s-lead", "s-lead")[0] is False)

# ---- B) the tool refuses before delivering --------------------------------
_sent = T._sessions({"action": "send", "session": "s-outside", "message": "do X"},
                    "s-lead")
check("B1 send to an unrelated agent is refused with 126 (no delivery)",
      _sent.get("ok") is False and _sent.get("exit_code") == 126
      and _sent.get("permission_denied") is True, _sent.get("error"))
_read = T._sessions({"action": "read", "session": "s-outside"}, "s-lead")
check("B2 read of an unrelated agent's transcript is refused with 126",
      _read.get("ok") is False and _read.get("exit_code") == 126, _read.get("error"))
_own = T._sessions({"action": "read", "session": "s-sub"}, "s-lead")
check("B3 read of your own report still works",
      _own.get("ok") is True and "session" in _own, _own.get("error"))
_arb = T._sessions({"action": "read", "session": "s-outside"}, "architect")
check("B4 the Architect reads any session",
      _arb.get("ok") is True, _arb.get("error"))

# ---- C) the Architect may tidy any chat -----------------------------------
check("C1 the Architect may reset/compact any session",
      T._may_manage("architect", "s-outside")[0] is True
      and T._may_manage("architect_7", "s-outside")[0] is True)
check("C2 a chief keeps the reporting-line rule (never sideways)",
      T._may_manage("s-lead", "s-worker")[0] is True
      and T._may_manage("s-lead", "s-outside")[0] is False)

# ---- D) the Architect: TEAM TOP LEADERS only ------------------------------
_arch_aid = reg.designate("architect", name="Architect")["agent"]["id"]
check("D1 a TOP leader reaches the Architect (by session id and by A-id)",
      T._may_message("s-lead", "architect")[0] is True
      and T._may_message("s-lead", _arch_aid)[0] is True)
check("D2 a SECOND-level manager cannot reach the Architect",
      T._may_message("s-sub", "architect")[0] is False)
check("D3 a second independent top leader may too (a team can have two)",
      T._may_message("s-granted", "architect")[0] is True)
check("D4 the root rule opens no sideways door",
      T._may_message("s-sub", "s-outside")[0] is False)

# ---- E) the same team may talk; it does NOT become a job scope ------------
from longrun.orchestrate import teams as TM  # noqa: E402
_team = TM.REGISTRY.create("Scope Test Team")["team"]["id"]
TM.REGISTRY.add_member(_team, SUB)
TM.REGISTRY.add_member(_team, OUTSIDE)
check("E1 two members of the same team may message each other (siblings)",
      T._may_message("s-sub", "s-outside")[0] is True
      and T._may_message("s-outside", "s-sub")[0] is True)
_job = LRA.execute("job.create", {"goal": "a message is not a job",
                                  "agents": ["s-outside"]}, run_id="s-sub")
check("E2 the same team does NOT widen the job scope (126)",
      _job.get("permission_denied") is True and _job.get("exit_code") == 126,
      _job.get("error") or _job)
check("E3 an agent outside that team is still refused",
      T._may_message("s-lead", "s-outside")[0] is False)

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
