#!/usr/bin/env python3
"""ea792c737b15 — the Doc Keeper is a recurring owner, ensured at boot and read back.

The gap (operator, 2026-12-31): R1 (autodebug-janitor, 04:00) fixes what goes
wrong in a run, R4 (harness-autoupdate, 02:00) edits code — NOTHING owned the
documents, so a stale document was invisible until an operator ran the script by
hand. This pins the new owner end to end:

  A  identity — `doc-keeper` is a resident SYSTEM session from the ONE
     `RESIDENTS` table (undeletable, closed by the same guards as the Janitor);
  B  pinned agent — `PINNED_AGENT_IDS` reserves the literal `DK`, so the
     routine's binding survives a registry reset without consuming an `A<n>`;
  C  the routine — `ensure()` registers `doc-keeper` (cadence READ FROM
     `config/docs.yaml` `doc_review.cron`, never a literal) and a second call
     reads it back instead of duplicating it, leaving the operator's edits alone;
  D  the round — the routine resolves to the Doc Keeper SESSION, is enabled, and
     its brief names the ONE procedure (skill `architecture-docs` §Review);
  E  boot — `httpapi` ensures the routine at boot, next to the residents.

Deterministic: temp stores, no model, no server, no network.
Run: python3 tests/acceptance/ea792c737b15_the_doc_keeper_routine_is_ensured_at_boot_and_read_back_from_the_registry.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-doc-keeper-pin-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
os.environ["LONGRUN_TEAMS_FILE"] = os.path.join(TMP, "teams.json")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_ROUTINES_FILE"] = os.path.join(TMP, "routines.json")
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_GRAPH_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import agents as AG            # noqa: E402
from longrun.agent import architect as A          # noqa: E402
from longrun.core import docreview as DR          # noqa: E402
from longrun.memory import stores                 # noqa: E402
from longrun.orchestrate import doc_keeper as DK  # noqa: E402
from longrun.orchestrate import routines as R     # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if (detail and not ok) else ""))


def _src(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


SID = A.DOC_KEEPER_SESSION_ID

# ---- A) identity: a resident SYSTEM session, from the ONE table -------------
check("A1 the doc keeper is a SYSTEM session", A.is_system_session(SID) is True)
check("A2 the ONE RESIDENTS table carries its (non-stateless, undeletable) row",
      (SID, A.DOC_KEEPER_TITLE, False, True) in A.RESIDENTS, A.RESIDENTS)
check("A3 SYSTEM_SESSIONS still derives from RESIDENTS only",
      A.SYSTEM_SESSIONS == tuple(r[0] for r in A.RESIDENTS) and SID in A.SYSTEM_SESSIONS)
check("A4 it is undeletable (the same guard as the Janitor)",
      A.is_undeletable(SID) is True)
check("A5 boot repairs every resident from the table, this one included",
      len(A.ensure_resident_sessions()) == len(A.RESIDENTS)
      and SID in [r.get("id") for r in A.ensure_resident_sessions()])
check("A6 its record is not stateless (the round log IS the transcript)",
      (stores.load_session(SID) or {}).get("stateless") is False)

# ---- B) the pinned agent code protects the routine binding ------------------
check("B1 PINNED_AGENT_IDS reserves the literal DK",
      AG.PINNED_AGENT_IDS.get(SID) == "DK", AG.PINNED_AGENT_IDS.get(SID))
check("B2 pin_code('DK') is the literal, never an A<n>", AG.pin_code("DK") == "DK")

# ---- C) the routine: cadence from config, idempotent, read back -------------
_conf_cron = DR.load_config(REPO)["cron"]
check("C0 the cadence comes from config/docs.yaml doc_review.cron",
      _conf_cron == "30 4 * * *", _conf_cron)
check("C1 the cadence is NOT a literal in the module",
      "30 4" not in _src("src", "longrun", "orchestrate", "doc_keeper.py"))
AG.REGISTRY.designate(SID, name=A.DOC_KEEPER_TITLE, kind="team")
_first = DK.ensure()
check("C2 ensure() registers the routine", _first.get("ok") is True
      and _first.get("created") is True, _first)
_row = _first.get("routine") or {}
check("C3 it carries the configured cron and the pinned agent id",
      _row.get("cron") == _conf_cron and _row.get("agent") == "DK", _row)
check("C4 it is enabled by default (the round runs tonight)",
      bool(_row.get("enabled")) is True, _row.get("enabled"))
_second = DK.ensure()
check("C5 a second ensure() reads it back instead of duplicating",
      _second.get("created") is False
      and (_second.get("routine") or {}).get("id") == _row.get("id"), _second)
_rows = [r for r in (R.REGISTRY.list() or {}).get("routines") or []
         if r.get("name") == DK.NAME]
check("C6 the registry really holds exactly ONE `doc-keeper`",
      len(_rows) == 1 and _rows[0].get("id") == _row.get("id"), _rows)
check("C7 read-back finds it by name, without owning an id list",
      (DK.registered() or {}).get("id") == _row.get("id"))

# ---- D) the round drives the Doc Keeper session, with the ONE procedure -----
check("D1 the routine resolves its agent to the Doc Keeper SESSION",
      R.REGISTRY._session_of("DK") == SID, R.REGISTRY._session_of("DK"))
check("D2 its brief names the CLI, the register rule and the skill section",
      all(s in DK.AIM for s in ("scripts/doc_review.py plan", "record", "stamp",
                                "architecture-docs", "gitevolve")), DK.AIM)

# ---- E) boot ensures it, next to the residents ------------------------------
_http = _src("src", "longrun", "core", "httpapi.py")
check("E1 boot ensures the Doc Keeper routine",
      "doc_keeper_boot.ensure()" in _http and "ensure_resident_sessions()" in _http)

print("---")
ok = sum(results)
print("doc-keeper-pin: %d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
