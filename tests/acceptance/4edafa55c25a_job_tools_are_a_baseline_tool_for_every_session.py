#!/usr/bin/env python3
"""4edafa55c25a — job tools are a baseline tool for every session.

Operator (2026-12-19), verbatim: *"I'd like that the job tool namespace is no more
achievable only by coordinators, but it's a baseline general tool, let me say."*

Before this, `job.*` carried `_origin: "delegation"` and its gate
(`architect.check_delegation`) refused any caller that was not a coordinator — an
agent with at least one direct report — so a leaf agent or a plain chat got exit
126 and had to escalate. It is now ordinary work for EVERY session, like
`subagent`, `batch` and `agentcall`.

The CASCADE rule is unchanged: a manager still reaches only its own subtree
(`coordinator_scope`), so widening the gate did not widen a manager's reach.

Contract pinned here (isolated stores — deterministic, no model, no server):
  A) GATE — `check_delegation("job.*")` passes for a leaf agent, a plain session
     and an unknown session; the coordinator pass is unchanged.
  B) ACCESS TRUTH — `access_class("job.*")` is "everyone", so the Tools panel
     stops labelling it "team lead"; the registry catalogue says the same.
  C) SCOPE — a coordinator keeps its SUBTREE; a caller with no subtree of its own
     is not fenced in (it reaches the org, like the Architect).
  D) BEHAVIOUR — a leaf may create a job naming an outsider; a coordinator naming
     an outsider is STILL refused (exit 126).

Run: python3 tests/acceptance/4edafa55c25a_....py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-4eda-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(TMP, "jobs.json")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_GRAPH_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import agents as AG            # noqa: E402
from longrun.agent import architect as LRA       # noqa: E402
from longrun.tools import registry as REG        # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


reg = AG.REGISTRY
LEAD = reg.designate("s-lead", name="Lead")["agent"]["id"]
SUB = reg.designate("s-sub", name="Sub", reports_to="s-lead")["agent"]["id"]
WORKER = reg.designate("s-worker", name="Worker", reports_to="s-sub")["agent"]["id"]
SOLO = reg.designate("s-solo", name="Solo")["agent"]["id"]
OTHER = reg.designate("s-other", name="Other")["agent"]["id"]

# ---- A) the gate no longer asks for a subtree -------------------------------
for verb in ("job.create", "job.dispatch", "job.get", "job.list", "job.delete"):
    ok, why = LRA.check_delegation(verb, "s-solo")
    check("A %s is open to a leaf agent" % verb, ok is True, why)
check("A a plain (non-agent) session may call job.create",
      LRA.check_delegation("job.create", "s-plain-chat")[0] is True,
      LRA.check_delegation("job.create", "s-plain-chat")[1])
check("A an unknown session may call job.create (no org record needed)",
      LRA.check_delegation("job.create", "s-nobody")[0] is True)
check("A a coordinator still passes",
      LRA.check_delegation("job.create", "s-lead")[0] is True)
check("A the Architect still passes",
      LRA.check_delegation("job.create", "architect")[0] is True)
check("A the refusal text no longer says 'not a coordinator'",
      "not a coordinator" not in LRA.check_delegation("job.create", "s-solo")[1])

# ---- B) access truth: the Tools panel reads this class ---------------------
check("B access_class(job.create) is 'everyone'",
      LRA.access_class("job.create") == "everyone", LRA.access_class("job.create"))
check("B access_class(job.delete) is 'everyone'",
      LRA.access_class("job.delete") == "everyone", LRA.access_class("job.delete"))
check("B job.* is still the delegation ORIGIN (policy class unchanged)",
      (REG.tool_spec("job.create") or {}).get("origin") == "delegation",
      (REG.tool_spec("job.create") or {}).get("origin"))

# ---- C) the scope: a manager keeps its subtree, a leaf is not fenced in ----
check("C a coordinator's scope is still its own SUBTREE",
      LRA.coordinator_scope("s-sub") == {SUB, WORKER}, LRA.coordinator_scope("s-sub"))
check("C the top lead still sees its whole cascade",
      LRA.coordinator_scope("s-lead") == {LEAD, SUB, WORKER},
      LRA.coordinator_scope("s-lead"))
check("C a leaf has NO subtree fence at the JOB gate (it reaches the org)",
      LRA.job_scope("s-solo") is None,
      LRA.job_scope("s-solo"))
check("C coordinator_scope keeps its org-chart meaning (a leaf = empty set)",
      LRA.coordinator_scope("s-solo") == set(),
      LRA.coordinator_scope("s-solo"))
check("C the Architect / operator are still unrestricted",
      LRA.coordinator_scope("architect") is None and LRA.coordinator_scope(None) is None)

# ---- C2) fail-closed: a BROKEN org chart must never widen ------------------
import longrun.agent.agents as _AG  # noqa: E402
_real_reports = _AG.REGISTRY.reports_of
_AG.REGISTRY.reports_of = lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("registry down"))
try:
    _broken = LRA.job_scope("s-lead")
finally:
    _AG.REGISTRY.reports_of = _real_reports
check("C2 a broken org chart fails CLOSED (empty scope, never the whole org)",
      _broken == set(), _broken)
check("C2 an intact registry is back after the fault",
      LRA.job_scope("s-lead") == {LEAD, SUB, WORKER}, LRA.job_scope("s-lead"))

# ---- D) behaviour: create a job across the org as a leaf -------------------
_leaf = LRA.execute("job.create", {"aim": "leaf job", "agents": [OTHER]},
                    run_id="s-solo")
check("D a leaf agent creates a job naming an outsider",
      _leaf.get("ok") is True and not _leaf.get("permission_denied"),
      _leaf.get("error") or _leaf.get("stdout"))
_out = LRA.execute("job.create", {"aim": "poach an outsider", "agents": [OTHER]},
                   run_id="s-lead")
check("D a coordinator naming an outsider is STILL refused (exit 126)",
      _out.get("permission_denied") is True and _out.get("exit_code") == 126,
      _out.get("error"))
_own = LRA.execute("job.create", {"aim": "own team", "agents": [SUB]},
                   run_id="s-lead")
check("D a coordinator still creates inside its subtree",
      _own.get("ok") is True, _own.get("error"))

# ---- E) the widened verbs: a leaf is not blocked, and delete still asks ----
for verb in ("job.dispatch", "job.list", "job.get", "job.delete"):
    _d, _r = REG.classify(verb, {"run_id": "s-solo"})
    check("E a leaf's %s is not denied by the gate" % verb, _d != "denied", _r)
# job.delete keeps its ask-first approval class even though the GATE is open.
_del = REG.tool_spec("job.delete") or {}
check("E job.delete still asks first (approval class unchanged)",
      _del.get("approval") == "required", _del.get("approval"))
# a coordinator's outsider refusal is STILL a real refusal — the gate is open, so the
# refusal comes from the HANDLER (check D above: exit 126 permission_denied), never from
# a silent retarget.
_out2 = LRA.execute("job.create", {"aim": "poach again", "agents": ["s-other"]},
                    run_id="s-lead")
check("E a coordinator's outsider job is still refused by the handler",
      _out2.get("permission_denied") is True and _out2.get("exit_code") == 126,
      _out2.get("error"))

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
