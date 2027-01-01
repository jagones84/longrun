#!/usr/bin/env python3
# REPIN-LOG 2027-01-01 sha256=c5d65163d290e4ea042d1469beef3e55de293a8f86bf13c0c18b0ab1e3d9c4d0 checks=40 justification: same pin, extended with F5-F8: a non-empty reap must ANNOUNCE jobs.pruned and an empty sweep must stay silent — the boot reap of 23 crew-less records was invisible before
"""3d2fcfc7d613 — a FINISHED job has a lifetime; work in flight never does.

Measured 2027-01-01 on the live home (`~/.longrun/data/jobs.json`) after the
operator asked *"i see jobs associated remains to sessions that has been reset
(so i ask you whats the lifecycle of jobs? when are they supposed to be deleted
as objects?)"*: 123 job records, 103 `done` / 19 `partial` / 1 `error`, the
oldest 18 days old, and NO deletion path in the store besides the operator's
one-by-one `job.delete`. Every comparable store carries a retention
(`cost_retention_days`, `graph_orphan_days`, `checkpoints.MAX_CHECKPOINTS`);
jobs.json had none — its SELECTION had a rule, its LIFETIME had none. 25 records
were still attached to sessions that had been RESET (identified by 0 messages
and 0 tool cards on disk), which is how the operator met the defect.

What this pins:
  A  a TERMINAL job closed longer ago than the window is reaped;
  B  a terminal job inside the window is kept;
  C  a job still in flight is NEVER reaped, however old (`running`, `created`,
     `blocked`, `queued`);
  D  a terminal job whose whole crew has been RELEASED is reaped at any age —
     including the empty-crew shape `scrub_agent` leaves on a session delete;
  E  `0` turns the age rule off (keep for ever) but NOT the abandonment rule;
  F  the reaped ids come back, the removal shares `delete`'s one door
     (a dependent's `blocked_by` is scrubbed and it is released), and the sweep
     is idempotent;
  G  an unreadable agent roster keeps everything (a bookkeeping sweep never
     deletes on a failed read);
  H  the default window comes from `config/jobs.yaml → jobs.retention_days`,
     the boot pass calls the sweep, and the operator has a door to it
     (CLI `jobs prune` + `POST /api/jobs/prune`).

Deterministic: no model, no network, no server.
Run: python3 tests/acceptance/3d2fcfc7d613_*.py
"""
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")

# Isolate the data home BEFORE any app import.
TMP = tempfile.mkdtemp(prefix="lr-jobs-prune-")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(TMP, "jobs.json")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
os.environ["LONGRUN_TEAMS_FILE"] = os.path.join(TMP, "teams.json")
os.environ["LONGRUN_ROLES_DIR"] = os.path.join(TMP, "roles")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_OPTIMIZER"] = "0"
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
from longrun.orchestrate import job_retention as ret  # noqa: E402
from longrun.orchestrate import jobs as jobs_mod  # noqa: E402

JOBS = jobs_mod.JOBS
NOW = time.time()
DAY = 86400.0

# Two live designations: their ids are the crew that must SURVIVE.
LIVE = agents_mod.REGISTRY.designate("live-worker", name="Live Worker")["agent"]["id"]
LIVE2 = agents_mod.REGISTRY.designate("live-lead", name="Live Lead")["agent"]["id"]
GONE = "A990"          # never designated: a released agent
GONE2 = "A991"         # never designated


def _seed(jid, status, crew, ended_days=None, blocked_by=None):
    """Write one job record straight into the store (create() refuses an empty
    crew — the very shape `scrub_agent` leaves behind)."""
    d = jobs_mod._load()
    d["jobs"][jid] = {
        "id": jid, "n": int(jid[1:]), "aim": "seed %s" % jid, "mode": "coordinator",
        "coordinator": crew[0] if crew else None, "agents": list(crew[1:]) if crew else [],
        "deps": {}, "blocked_by": list(blocked_by or []), "labels": [], "priority": 0,
        "comments": [], "runs": {}, "subjobs": {}, "status": status,
        "created": NOW - (ended_days or 0) * DAY - 3600,
        "ended": (NOW - ended_days * DAY) if ended_days is not None else None,
    }
    jobs_mod._save(d)


# ── A/B · the age rule, both sides of the window ────────────────────────────
_seed("J1", "done", [LIVE], ended_days=40)      # outside a 30-day window
_seed("J2", "done", [LIVE], ended_days=1)       # inside it
_seed("J3", "error", [LIVE, LIVE2], ended_days=45)
_seed("J4", "partial", [LIVE2], ended_days=0.5)
out = ret.prune(days=30)
check("A1 a terminal job past the window is reaped", "J1" in out["deleted"], str(out["deleted"]))
check("A2 an old FAILED job is reaped too", "J3" in out["deleted"], str(out["deleted"]))
check("A3 the count matches the list", out["count"] == len(out["deleted"]), str(out))
check("A4 its record is really gone from the store", JOBS.get("J1") is None)
check("B1 a terminal job INSIDE the window is kept", "J2" not in out["deleted"], str(out["deleted"]))
check("B2 the freshly closed one survives", "J4" not in out["deleted"], str(out["deleted"]))
check("B3 the survivors are still readable", JOBS.get("J2") is not None and JOBS.get("J4") is not None)
check("B4 `kept` is the true remaining count",
      out["kept"] == len(jobs_mod._load()["jobs"]), "%s vs %s"
      % (out["kept"], len(jobs_mod._load()["jobs"])))

# ── C · work in flight is never reaped, however old ─────────────────────────
_seed("J5", "running", [LIVE], ended_days=400)
_seed("J6", "created", [LIVE], ended_days=400)
_seed("J7", "blocked", [LIVE], ended_days=400, blocked_by=["J6"])
_seed("J8", "queued", [LIVE], ended_days=400)
out = ret.prune(days=30)
for _i, jid in enumerate(("J5", "J6", "J7", "J8")):
    check("C%d a %s job is untouched at any age" % (_i + 1, (JOBS.get(jid) or {}).get("status")),
          jid not in out["deleted"] and JOBS.get(jid) is not None, str(out["deleted"]))

# ── D · a released crew is unreachable: reap at ANY age, even empty-crew ────
_seed("J9", "done", [GONE], ended_days=0.01)            # released, seconds old
_seed("J10", "partial", [LIVE2, GONE2], ended_days=0.01)  # one member alive -> kept
_seed("J11", "done", [], ended_days=0.01)               # the scrub_agent shape
_seed("J12", "done", [LIVE], ended_days=0.01)           # a fully live crew
out = ret.prune(days=30)
check("D1 a job whose only agent was released is reaped at once",
      "J9" in out["deleted"], str(out["deleted"]))
check("D2 a job with ONE live member is kept",
      "J10" not in out["deleted"] and JOBS.get("J10") is not None, str(out["deleted"]))
check("D3 the empty-crew ghost of a session delete is reaped",
      "J11" in out["deleted"], str(out["deleted"]))
check("D4 a fully live crew is kept", "J12" not in out["deleted"], str(out["deleted"]))

# ── E · 0 = keep for ever on AGE, never on abandonment ──────────────────────
_seed("J13", "done", [LIVE], ended_days=3650)   # ancient, live crew
_seed("J14", "done", [GONE], ended_days=3650)   # ancient, released crew
out = ret.prune(days=0)
check("E1 `days=0` disables the age rule (the ancient live job survives)",
      "J13" not in out["deleted"] and JOBS.get("J13") is not None, str(out["deleted"]))
check("E2 the abandoned job is still reaped at days=0",
      "J14" in out["deleted"], str(out["deleted"]))
check("E3 no cutoff is reported when the age rule is off",
      out["cutoff"] is None, str(out["cutoff"]))

# ── F · one removal door: dependents unblocked, sweep idempotent ────────────
_seed("J15", "done", [LIVE], ended_days=40)
_seed("J16", "blocked", [LIVE], blocked_by=["J15"])
out = ret.prune(days=30)
j16 = JOBS.get("J16") or {}
check("F1 the blocker is reaped", "J15" in out["deleted"], str(out["deleted"]))
check("F2 the dependent's blocked_by is scrubbed of the gone id",
      "J15" not in (j16.get("blocked_by") or []), str(j16.get("blocked_by")))
check("F3 the released dependent is no longer `blocked`",
      j16.get("status") == "created", str(j16.get("status")))
check("F4 a second sweep deletes nothing (idempotent)",
      ret.prune(days=30)["count"] == 0, str(ret.prune(days=30)))

# ── F5/F6/F7 · a reap is ANNOUNCED, an empty sweep is silent ────────────────
# The first boot of this rule reaped 23 records on the live home (123 → 100);
# a bookkeeping sweep that deletes without saying so is not auditable.
from longrun.core import events as events_mod  # noqa: E402

_seen = []
_real_publish = events_mod.publish
events_mod.publish = lambda kind, **kw: _seen.append((kind, kw))
_seed("J19", "done", [GONE], ended_days=0.01)
_announced = ret.prune(days=30)
events_mod.publish = _real_publish
check("F5 a non-empty reap is announced as `jobs.pruned`",
      [k for k, _ in _seen] == ["jobs.pruned"], str(_seen))
check("F6 the announcement names the count and the ids",
      bool(_seen) and _seen[0][1].get("count") == 1
      and _seen[0][1].get("ids") == ["J19"], str(_seen))
_seen.clear()
events_mod.publish = lambda kind, **kw: _seen.append((kind, kw))
ret.prune(days=30)
events_mod.publish = _real_publish
check("F7 an empty sweep announces nothing", _seen == [], str(_seen))
check("F8 the reaped ids come back to the caller",
      _announced.get("deleted") == ["J19"], str(_announced.get("deleted")))

# ── G · an unreadable roster keeps everything ───────────────────────────────
_seed("J17", "done", [GONE], ended_days=0.01)
_real = ret.crew_alive
ret.crew_alive = lambda: set()
out = ret.prune(days=30)
ret.crew_alive = _real
check("G1 a failed roster read reaps nothing by abandonment",
      "J17" not in out["deleted"] and JOBS.get("J17") is not None, str(out["deleted"]))
check("G2 the roster itself IS read when available (the sweep is not dead code)",
      bool(_real()), str(sorted(_real())))

# ── H · the wiring: config window, boot pass, operator door ─────────────────
cfg = jobs_mod.config()
check("H1 the config exposes an int retention window",
      isinstance(cfg.get("retention_days"), int) and cfg["retention_days"] >= 0,
      str(cfg.get("retention_days")))
_jobs_src = open(os.path.join(SRC, "longrun", "orchestrate", "jobs.py"), encoding="utf-8").read()
check("H2 the window is clamped to the form's own bound",
      'out["retention_days"] = max(0, min(int(out["retention_days"]), 3650))' in _jobs_src)
check("H3 prune() with no argument uses THAT window (never a second default)",
      ret.prune()["retention_days"] == cfg["retention_days"],
      "%s vs %s" % (ret.prune()["retention_days"], cfg["retention_days"]))
check("H4 the shipped default is 30 days",
      jobs_mod._JOBS_DEFAULTS["retention_days"] == 30,
      str(jobs_mod._JOBS_DEFAULTS["retention_days"]))

_httpapi = open(os.path.join(SRC, "longrun", "core", "httpapi.py"), encoding="utf-8").read()
_boot = _httpapi.split("_jobs.JOBS.reconcile()", 1)
check("H5 the boot pass sweeps the job store right after the re-arm sweep",
      len(_boot) == 2 and "_job_retention.prune()" in _boot[1][:600],
      "not found after reconcile")

_orch = open(os.path.join(SRC, "longrun", "orchestrate", "orchestration.py"), encoding="utf-8").read()
check("H6 POST /api/jobs/prune is routed to the sweep",
      'path == "/api/jobs/prune"' in _orch and "_job_retention.prune(days=" in _orch)

_forge = open(os.path.join(SRC, "longrun", "core", "forge.py"), encoding="utf-8").read()
check("H7 the CLI declares the `prune` action and its route",
      '"api_jobs_prune"' in _forge and '"prune"]' in _forge
      and 'args.action == "prune"' in _forge)

_yaml_txt = open(os.path.join(REPO, "config", "jobs.yaml"), encoding="utf-8").read()
_ex_txt = open(os.path.join(REPO, "config", "examples", "jobs.example.yaml"),
               encoding="utf-8").read()
check("H8 the shipped config and its example both declare the knob",
      "retention_days: 30" in _yaml_txt and "retention_days: 30" in _ex_txt)

_settings = open(os.path.join(SRC, "longrun", "core", "settings.py"), encoding="utf-8").read()
check("H9 the Settings form exposes it (no knob without a door)",
      '_f("retention_days"' in _settings)

check("H10 terminal statuses are exactly the ended ones",
      ret.TERMINAL_STATUSES == ("done", "partial", "error"),
      str(ret.TERMINAL_STATUSES))
check("H11 the sweep lives in ONE home — jobs.py keeps the store, not a second copy",
      "def prune(" not in _jobs_src and "_crew_alive" not in _jobs_src)
check("H12 the reaping goes through the store's own delete door (no second removal)",
      "(jobs_mod.JOBS.delete(jid) or {}).get(\"ok\")" in open(
          os.path.join(SRC, "longrun", "orchestrate", "job_retention.py"),
          encoding="utf-8").read())
check("H13 the module lives in the running app's package, not in the pure CLI checks",
      os.path.isfile(os.path.join(SRC, "longrun", "orchestrate", "job_retention.py"))
      and not os.path.isfile(os.path.join(SRC, "longrun", "harness", "checks",
                                          "job_retention.py")))

print("\n%d/%d checks passed" % (len(CHECKS) - len(FAILED), len(CHECKS)))
if FAILED:
    print("FAILED: " + ", ".join(FAILED))
    sys.exit(1)
