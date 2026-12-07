#!/usr/bin/env python3
"""1d3a9f98a73c — RI-1b: the write path NAMES an unresolved agent reference, never blocks it.

Topic: the IIT-vs-harness report's coherence verdict applied at the write path. Jobs
and teams reference agents by A-id; the write path deliberately TOLERATES an unresolved
id (a job with a gone agent fails loudly at dispatch/run — c8a3f8dd8080 E1-E3), so a create must
NEVER be refused. What was missing: the response never said WHICH ref did not resolve,
so the drift stayed silent. `jobs.create/update` and `teams.add_member/set_members` now
carry an additive `unresolved: [ids]` computed by ONE reader, `agents.missing_refs`.

What this pins:

  A  `agents.missing_refs` — real ids resolve, fake ids are named, deduped, falsy
     skipped, empty/None tolerated;
  B  `jobs.create` still returns ok:true for a fake id (the c8a3f8dd8080 contract) but the
     fake id appears in `unresolved`; a real agent yields `unresolved == []`;
  C  `jobs.update` reports the unresolved ref of the EDITED job;
  D  `teams.add_member` / `teams.set_members` report the unresolved member; a real
     agent yields `unresolved == []`.

Deterministic: no model, no network, no server.
Run: python3 tests/acceptance/1d3a9f98a73c_unresolved_refs.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
TMP = tempfile.mkdtemp(prefix="sf-v1337-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(TMP, "jobs.json")
os.environ["LONGRUN_TEAMS_FILE"] = os.path.join(TMP, "teams.json")
os.environ["LONGRUN_OPTIMIZER"] = "0"
for d in ("sessions", "graphs"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
if SRC not in sys.path:
    sys.path.insert(0, SRC)

FAILED = []
CHECKS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" — %s" % (detail,)) if detail else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


from longrun.agent import agents as agents_mod   # noqa: E402
from longrun.orchestrate import jobs as jobs_mod  # noqa: E402
from longrun.orchestrate import teams as teams_mod  # noqa: E402

# two REAL agents live in the isolated roster
AID = agents_mod.REGISTRY.designate("sess-a", name="Alpha")["agent"]["id"]
BID = agents_mod.REGISTRY.designate("sess-b", name="Beta")["agent"]["id"]

# ── A · the reader ──────────────────────────────────────────────────────────
check("A1 a real id is not missing", agents_mod.missing_refs([AID]) == [], AID)
check("A2 a fake id is named", agents_mod.missing_refs(["A9999"]) == ["A9999"])
check("A3 mixed keeps only the missing ones",
      agents_mod.missing_refs([AID, "A9999", BID]) == ["A9999"])
check("A4 duplicates collapse", agents_mod.missing_refs(["A9", "A9"]) == ["A9"])
check("A5 falsy ids are skipped", agents_mod.missing_refs(["", None, AID]) == [])
check("A6 empty / None / no-arg is []",
      agents_mod.missing_refs([]) == [] and agents_mod.missing_refs(None) == [])

# ── B · jobs.create names it, never blocks (the c8a3f8dd8080 contract) ───────────────
fake = jobs_mod.JOBS.create("phantom", coordinator="A9999", agents=["A9999", "A8888"])
check("B1 a fake-id job is still CREATED (never refused)", fake.get("ok") is True, fake.get("ok"))
check("B2 the create reports the unresolved refs",
      sorted(fake.get("unresolved") or []) == ["A8888", "A9999"], fake.get("unresolved"))
real = jobs_mod.JOBS.create("real work", coordinator=AID, agents=[AID, BID])
check("B3 a fully resolved job reports no unresolved ref", real.get("unresolved") == [],
      real.get("unresolved"))
# the persisted job carries no transient key — only the RESPONSE does
stored = jobs_mod.JOBS.get((fake.get("job") or {}).get("id")) or {}
check("B4 `unresolved` is a response field, not stored on the job", "unresolved" not in stored,
      list(stored))

# ── C · jobs.update reports the edited job's unresolved ref ──────────────────
jid = (real.get("job") or {}).get("id")
upd = jobs_mod.JOBS.update(jid, agents=["A7777"])
check("C1 an edit to a fake worker reports it",
      upd.get("ok") is True and upd.get("unresolved") == ["A7777"], upd.get("unresolved"))
back = jobs_mod.JOBS.update(jid, agents=[AID])
check("C2 an edit back to a real worker is clean", back.get("unresolved") == [], back.get("unresolved"))

# ── D · team membership names it ────────────────────────────────────────────
tid = teams_mod.REGISTRY.create("Probe Team")["team"]["id"]
am = teams_mod.REGISTRY.add_member(tid, "A6666")
check("D1 add_member still succeeds but reports the missing member",
      am.get("ok") is True and am.get("unresolved") == ["A6666"], am.get("unresolved"))
am2 = teams_mod.REGISTRY.add_member(tid, AID)
check("D2 adding a real member keeps it clean (existing fake still named)",
      am2.get("unresolved") == ["A6666"], am2.get("unresolved"))
sm = teams_mod.REGISTRY.set_members(tid, [AID, BID])
check("D3 set_members to real ids is clean", sm.get("unresolved") == [], sm.get("unresolved"))
sm2 = teams_mod.REGISTRY.set_members(tid, [AID, "A5555"])
check("D4 set_members names a missing member", sm2.get("unresolved") == ["A5555"], sm2.get("unresolved"))

print("\n%d/%d checks passed" % (len(CHECKS) - len(FAILED), len(CHECKS)))
if FAILED:
    print("FAILED: " + ", ".join(FAILED))
    sys.exit(1)
