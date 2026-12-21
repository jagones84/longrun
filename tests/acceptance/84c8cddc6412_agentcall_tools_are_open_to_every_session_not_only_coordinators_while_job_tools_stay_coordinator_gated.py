#!/usr/bin/env python3
"""84c8cddc6412 — agentcall is open to EVERY session; job.* stays coordinator-gated.

Operator (2026-12-16): the `agentcall` family (launch/steer/read/wait/stop —
call a teammate's session, get its reply) was reachable only by coordinators
(agents with direct reports) because it shares the `delegation` origin with
`job.*`. A plain session — even a leaf agent with a real need to ask a peer —
got exit 126 and had to escalate or improvise. Order: open agentcall to all
sessions, cut the knot; job.* (team-job management) keeps its coordinator
gate. Anti-abuse already in place and NOT weakened here: per-agent daily
budget (a spent agent runs no turn), bounded waits (<=3600s), idempotency
keys, authority_root chain cap; PLUS the one guardrail this change adds —
a peer-call DEPTH cap (MAX_PEER_DEPTH in agentcall, aligned with the
handoff-depth check's <=3): a worker launched via agentcall that is already
at the cap cannot launch a further peer chain.

Contract pinned here:
  A) GATE — check_delegation("agentcall.*", <any session>) is True: leaf
     agent, non-agent session, unknown session. job.* verdicts UNCHANGED
     (leaf still denied, coordinator still allowed).
  B) PEER ENGINE — architect.execute("job.create", {_peer_call: True}) from
     a leaf caller succeeds and may name a worker OUTSIDE any subtree of
     the caller; the same call WITHOUT the marker is still scope-denied.
  C) ACCESS TRUTH — access_class("agentcall.launch") == "everyone" while
     access_class("job.create") == "coordinator".
  D) DEPTH CAP — agentcall._peer_depth follows assigned_by chains of
     running jobs; MAX_PEER_DEPTH exists and is <= 3.

Deterministic: temp stores, no model, no server, no network.
Run: python3 tests/acceptance/84c8cddc6412_agentcall_tools_are_open_to_every_session_not_only_coordinators_while_job_tools_stay_coordinator_gated.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-84c8-")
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

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


reg = AG.REGISTRY
LEAD = reg.designate("s-lead", name="Lead")["agent"]["id"]
WORKER = reg.designate("s-worker", name="Worker", reports_to="s-lead")["agent"]["id"]
SOLO = reg.designate("s-solo", name="Solo")["agent"]["id"]

# ---- A) the gate ------------------------------------------------------------
for verb in ("agentcall.launch", "agentcall.read", "agentcall.wait",
             "agentcall.steer", "agentcall.stop"):
    check("A %s open to a leaf agent" % verb,
          LRA.check_delegation(verb, "s-solo")[0] is True,
          LRA.check_delegation(verb, "s-solo")[1])
check("A agentcall open to a non-agent session",
      LRA.check_delegation("agentcall.launch", "s-plain-session")[0] is True)
# 2026-12-19 (operator: *"the job tool namespace is no more achievable only by
# coordinators, but it's a baseline general tool"*): job.* is OPEN to a leaf too.
check("A job.create is open to a leaf (baseline tool, 2026-12-19)",
      LRA.check_delegation("job.create", "s-solo")[0] is True)
check("A job.create still allowed to a coordinator",
      LRA.check_delegation("job.create", "s-lead")[0] is True)
check("A delegation gate with peer marker allows job.create for a leaf",
      LRA.check_delegation("job.create", "s-solo", peer=True)[0] is True)

# ---- B) the peer engine path -------------------------------------------------
res = LRA.execute("job.create",
                  {"aim": "peer probe", "agents": [SOLO], "_peer_call": True},
                  run_id="s-worker")
check("B peer-marked job.create from a leaf succeeds, any worker",
      res.get("ok") is True, res.get("error") or res.get("stdout"))
res2 = LRA.execute("job.create",
                   {"aim": "peer probe (unmarked)", "agents": [SOLO]},
                   run_id="s-worker")
# 2026-12-19: the unmarked call now passes the same gate (job.* is baseline).
# 2026-12-22 (02640d43a46b): the second create carries its own aim — an
# IDENTICAL aim+coordinator+workers create is now refused as a duplicate of
# the still-created first job (the ASKME J20-J30 dedup). The gate assertion
# below is unchanged: the unmarked call must still succeed.
check("B unmarked job.create from a leaf succeeds (baseline tool)",
      res2.get("ok") is True, res2.get("error"))

# ---- C) access truth ----------------------------------------------------------
check("C access_class(agentcall.launch) == everyone",
      LRA.access_class("agentcall.launch") == "everyone",
      LRA.access_class("agentcall.launch"))
check("C access_class(job.create) == everyone (baseline tool)",
      LRA.access_class("job.create") == "everyone",
      LRA.access_class("job.create"))

# ---- D) depth cap -------------------------------------------------------------
try:
    from longrun.tools.promoted import agentcall as AC
    check("D MAX_PEER_DEPTH exists and is <= 3",
          isinstance(AC.MAX_PEER_DEPTH, int) and 1 <= AC.MAX_PEER_DEPTH <= 3,
          getattr(AC, "MAX_PEER_DEPTH", None))
    check("D _peer_depth of an idle caller is 0",
          AC._peer_depth("s-solo") == 0, AC._peer_depth("s-solo"))
except Exception as e:  # noqa: BLE001
    check("D agentcall depth-cap surface importable", False, e)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
