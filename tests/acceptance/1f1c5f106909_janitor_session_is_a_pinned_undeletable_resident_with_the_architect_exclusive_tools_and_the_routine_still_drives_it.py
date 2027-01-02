#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the janitor (`Janitor (autofix)`) is a PINNED resident session.) — pins wording/structure/call-shape in agent, core; drift reddens it with the behaviour intact
"""1f1c5f106909 — the janitor (`Janitor (autofix)`) is a PINNED resident session.

Operator (2026-12-17): the janitor must be undeletable like the Architect and
reach the SAME exclusive (`namespace.tool`) tools as the Architect / Telegram
twin, with the permission wired through the ONE existing home — never a second
gate. This pins the contract end to end:

  A  identity — the janitor id is a SYSTEM session (`is_system_session`), and the
     ONE `RESIDENTS` table carries its (stateless=False, undeletable=True) row;
  B  privilege — `session_has_access` / `access_from_record` grant it WITHOUT any
     `allow_architect` field (source `system`), and the audit lists it as such;
  C  deletion — `is_undeletable` is True, and the HTTP delete cascade refuses it
     with 403 (the SAME guard the Architect uses, no duplicated check);
  D  pinned agent code — `PINNED_AGENT_IDS` reserves its `A8`, so the routine's
     `agent: A8` binding survives a registry reset;
  E  the routine — the `autodebug-janitor` routine is bound to that agent id and
     still resolves to the janitor SESSION (the night round still lands).

Deterministic: temp stores, no model, no server, no network.
Run: python3 tests/acceptance/1f1c5f106909_janitor_session_is_a_pinned_undeletable_resident_with_the_architect_exclusive_tools_and_the_routine_still_drives_it.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-janitor-pin-")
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
from longrun.core import httpapi as H             # noqa: E402
from longrun.memory import stores                 # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if (detail and not ok) else ""))


JID = A.JANITOR_SESSION_ID

# ---- A) identity: a SYSTEM resident, from the ONE table ---------------------
check("A1 the janitor id is a SYSTEM session", A.is_system_session(JID) is True)
check("A2 the architect and telegram stay SYSTEM sessions",
      A.is_system_session("architect") and A.is_system_session("telegram"))
check("A3 the ONE RESIDENTS table carries the janitor row",
      (JID, A.JANITOR_TITLE, False, True) in A.RESIDENTS, A.RESIDENTS)
check("A4 SYSTEM_SESSIONS derives from RESIDENTS (no second literal list)",
      A.SYSTEM_SESSIONS == tuple(r[0] for r in A.RESIDENTS)
      and JID in A.SYSTEM_SESSIONS)
check("A5 UNDELETABLE_SESSIONS holds every pinned resident but telegram",
      set(A.UNDELETABLE_SESSIONS) == {"architect", JID, A.DOC_KEEPER_SESSION_ID}
      and "telegram" not in A.UNDELETABLE_SESSIONS, A.UNDELETABLE_SESSIONS)
check("A6 the boot ensure creates it with system+undeletable flags",
      A.ensure_janitor_session() is not None)
_sess = stores.load_session(JID) or {}
check("A7 the record carries system/undeletable/allow_architect",
      _sess.get("system") is True and _sess.get("undeletable") is True
      and _sess.get("allow_architect") is True, _sess.get("undeletable"))
check("A8 it is NOT stateless (its transcript is the round log)",
      _sess.get("stateless") is False, _sess.get("stateless"))
check("A9 ensure_resident_sessions() repairs every resident from the table",
      len(A.ensure_resident_sessions()) == len(A.RESIDENTS))

# ---- B) privilege: the SAME gate, no `allow_architect` needed ---------------
check("B1 session_has_access grants the janitor", A.session_has_access(JID) is True)
check("B2 access_from_record grants it with NO explicit field",
      A.access_from_record({"id": JID}) is True)
check("B3 the effective map marks it True",
      A.effective_access_map([{"id": JID}]).get(JID) is True)
rows = {r["session"]: r for r in A.privileged_sessions()}
check("B4 the audit lists it with source `system`",
      (rows.get(JID) or {}).get("source") == "system", rows.get(JID))
check("B5 the audit lists architect+telegram as `system` too",
      (rows.get("architect") or {}).get("source") == "system"
      and (rows.get("telegram") or {}).get("source") == "system")
# The privilege is the ONE tri-state (`access_from_record`): a resident carries an
# explicit `allow_architect: True` on its record, so removing ONLY the set
# membership still grants. Dropping BOTH the membership and the record flag must
# revoke — which proves there is no hidden third check.
_orig = A.SYSTEM_SESSIONS
_orig_sess = stores.load_session(JID)
try:
    A.SYSTEM_SESSIONS = tuple(s for s in _orig if s != JID)
    _no_flag = dict(_orig_sess)
    _no_flag.pop("allow_architect", None)
    stores.save_session(_no_flag)
    check("B6 with the set membership AND the record flag gone, access is revoked",
          A.session_has_access(JID) is False)
finally:
    A.SYSTEM_SESSIONS = _orig
    stores.save_session(_orig_sess)
check("B7 the record flag alone still grants (the ONE tri-state home)",
      A.session_has_access(JID) is True)

# ---- C) deletion: the SAME guard refuses it --------------------------------
check("C1 is_undeletable(janitor) is True", A.is_undeletable(JID) is True)
check("C2 is_undeletable(architect) is True", A.is_undeletable("architect") is True)
check("C3 a plain session is still deletable",
      A.is_undeletable("a-plain-session") is False)
res = H.delete_session(JID)
check("C4 the delete cascade refuses the janitor with 403",
      res.get("ok") is False and res.get("status") == 403, res)
check("C5 the refusal names it a permanent system session",
      "permanent system session" in str(res.get("error") or ""), res.get("error"))
check("C6 the session file survives the refused delete",
      os.path.isfile(os.path.join(os.environ["LONGRUN_SESSIONS_DIR"], JID + ".json")))
# The delete guard must read the ONE `is_undeletable`, never a second literal.
_g = open(os.path.join(REPO, "src", "longrun", "core", "httpapi.py"),
          encoding="utf-8").read()
check("C7 the delete guard calls is_undeletable (no duplicated check)",
      "_arch_guard.is_undeletable(sid)" in _g
      and "if _arch_guard.is_system_session(sid):" not in _g)

# ---- D) the pinned agent code protects the routine binding ------------------
check("D1 PINNED_AGENT_IDS reserves the janitor's A8",
      AG.PINNED_AGENT_IDS.get(JID) == 8, AG.PINNED_AGENT_IDS.get(JID))
check("D2 pin_code(8) is `A8`", AG.pin_code(8) == "A8")
_a = open(os.path.join(REPO, "src", "longrun", "agent", "architect.py"),
          encoding="utf-8").read()
check("D3 the boot ensure loops over the ONE RESIDENTS table",
      "def ensure_resident_sessions(" in _a
      and "for sid, title, stateless, undeletable in RESIDENTS:" in _a)
check("D4 boot calls ensure_resident_sessions()",
      "ensure_resident_sessions()" in _g)

# ---- E) the routine still drives the janitor -------------------------------
from longrun.orchestrate import routines as R      # noqa: E402
rec = AG.REGISTRY.designate(JID, name=A.JANITOR_TITLE, kind="team")
check("E1 the janitor's agent record is pinned to A8",
      (rec.get("agent") or {}).get("id") == "A8", rec)
R.REGISTRY.create(agent="A8", name="autodebug-janitor", cron="0 4 * * *",
                  aim="janitor round")
check("E2 the routine resolves A8 to the janitor SESSION",
      R.REGISTRY._session_of("A8") == JID, R.REGISTRY._session_of("A8"))
check("E3 the routine is stored and enabled",
      any(r.get("name") == "autodebug-janitor" and r.get("enabled")
          for r in R.REGISTRY.list().get("routines") or []))

print("---")
ok = sum(results)
print("janitor-pin: %d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
