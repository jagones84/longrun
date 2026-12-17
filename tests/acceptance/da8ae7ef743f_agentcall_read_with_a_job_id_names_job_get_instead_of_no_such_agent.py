#!/usr/bin/env python3
"""da8ae7ef743f — a job id passed to an agent verb says SO, not "no such agent".

autodebug 20261216-2350 (muse-verify-agentcall): `agentcall.read {"agent":"J7"}`
answered "no such agent: J7". The caller had to read the schema to discover that
J7 is a JOB id and that `job.get` is the verb that takes it. Both call sites
(`architect._delegate_status`, `tools/promoted/agentcall._resolve_delegate`)
now share ONE helper, `architect.agent_ref_error`.

Locked here (isolated stores — deterministic, no model, no server):
  A) every agent verb that misses on a bare job id names the mistake + job.get;
  B) a genuinely unknown agent ref still says "no such agent: <ref>" untouched;
  C) agentcall.read reaches that message end to end through the dispatcher.
Run: python3 tests/acceptance/da8ae7ef743f_....py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-da8ae-")
for k, v in {
    "LONGRUN_AGENTS_FILE": os.path.join(TMP, "agents.json"),
    "LONGRUN_SESSIONS_DIR": os.path.join(TMP, "sessions"),
    "LONGRUN_GRAPH_DIR": os.path.join(TMP, "graphs"),
    "LONGRUN_DB": os.path.join(TMP, "events.db"),
    "LONGRUN_CONFIG_DIR": os.path.join(TMP, "cfg"),
    "LONGRUN_JOBS_FILE": os.path.join(TMP, "jobs.json"),
    "LONGRUN_TEAMS_FILE": os.path.join(TMP, "teams.json"),
    "LONGRUN_MESSAGES_DIR": os.path.join(TMP, "messages"),
}.items():
    os.environ[k] = v
for d in ("sessions", "graphs", "cfg", "messages"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import agents as AG            # noqa: E402
from longrun.agent import architect as ARCH       # noqa: E402
from longrun.tools import tools as T              # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


AG.REGISTRY.designate("sess-top", name="Top")

# --- A: the helper itself -----------------------------------------------------
for jid in ("J7", "j7", "J12.3"):
    msg = ARCH.agent_ref_error(jid)
    check("A %s names the job mismatch and job.get" % jid,
          "job id" in msg and "job.get" in msg and jid in msg, msg)

# --- B: unknown agent text untouched ------------------------------------------
msg = ARCH.agent_ref_error("A999")
check("B unknown agent keeps the old wording",
      msg == "no such agent: A999", msg)

# --- C: through the dispatcher, end to end ------------------------------------
r = T.execute("agentcall.read", {"agent": "J7"}, run_id="sess-top")
err = str(r.get("error") or "")
check("C agentcall.read on a job id explains it is a job, not an agent",
      r.get("ok") is False and "job id" in err and "job.get" in err, err)
r = ARCH.execute("delegate.status", {"agent": "J7", "_peer_call": True},
                  run_id="sess-top")
err = str(r.get("error") or "")
check("C delegate.status carries the SAME message (one helper)",
      r.get("ok") is False and err == ARCH.agent_ref_error("J7"), err)

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
