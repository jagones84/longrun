#!/usr/bin/env python3
"""5d3571df0313 — architect and telegram twin share one delegation roster and the same dispatch rule

WHY (operator, 2026-12-09): "rendili identici … a parte il delta di Telegram …
entrambi possono usare dispatch o graph." The twin had the SAME permission gate
(`can_delegate` already reaches the whole org) but its prompt was built from its
OWN empty subtree, so the whole "Your team" block was missing and the model had
no roster to dispatch to. The twin must read the Architect's LIVE org: same
roster, same `dispatch` rule. A normal agent still gets only its own direct
reports.

DETERMINISTIC (battery): the gate isolates every test with a throwaway
`LONGRUN_DATA_DIR`, so the live org chart does not exist there. The pin seeds its
OWN org into that throwaway registry before importing Longrun — it must never
read (let alone overwrite) the operator's live `agents.json`. Shape mirrors the
real store: `architect`/`telegram` are rootless system sessions, `A1` is the
Architect's agent id, `A59` owns `A60`/`A61`, `A81` is a reportless manager.

Run: python3 tests/acceptance/5d3571df0313_architect_and_telegram_twin_share_one_delegation_roster_and_the_same_dispatch_rule.py
"""
import json
import os
import sys
import tempfile

# Point every Longrun store at a throwaway dir BEFORE importing the package:
# `longrun.agent.agents` resolves its AGENTS_FILE at import time. This keeps the
# operator's live org untouched whether the pin runs in the battery or by hand.
_TMP = tempfile.mkdtemp(prefix="sf-twin-parity-")
for _k, _sub in (("LONGRUN_DATA_DIR", "data"),
                 ("LONGRUN_CONFIG_DIR", "cfg"),
                 ("LONGRUN_SESSIONS_DIR", "sessions"),
                 ("LONGRUN_ROLES_DIR", "roles"),
                 ("LONGRUN_GRAPH_DIR", "graphs"),
                 ("LONGRUN_RUNS_DIR", "runs")):
    _p = os.path.join(_TMP, _sub)
    os.makedirs(_p, exist_ok=True)
    os.environ[_k] = _p
os.environ.setdefault("LONGRUN_OFFLINE", "1")

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import agents as _ag                 # noqa: E402
from longrun.agent import architect                     # noqa: E402
from longrun.model import prompt                        # noqa: E402

# The fixture org: two rootless system sessions plus one three-level line, so a
# roster member can be an orchestrator (A59) and a leaf (A60/A61).
_FIXTURE = {
    "seq": 81,
    "agents": {
        "architect": {"id": "A1", "n": 1, "session": "architect",
                      "name": "Architect", "reports_to": None, "kind": "session"},
        "telegram": {"id": "AX", "session": "telegram",
                     "name": "Telegram", "reports_to": None, "kind": "session"},
        "s-a59": {"id": "A59", "n": 59, "session": "s-a59",
                  "name": "Router Lead", "reports_to": "A1", "kind": "team"},
        "s-a60": {"id": "A60", "n": 60, "session": "s-a60",
                  "name": "Model Integrator", "reports_to": "A59", "kind": "team"},
        "s-a61": {"id": "A61", "n": 61, "session": "s-a61",
                  "name": "HF Scout", "reports_to": "A59", "kind": "team"},
        "s-a81": {"id": "A81", "n": 81, "session": "s-a81",
                  "name": "Role Steward", "reports_to": "A1", "kind": "team"},
    },
}
os.makedirs(os.path.dirname(_ag.AGENTS_FILE), exist_ok=True)
with open(_ag.AGENTS_FILE, "w", encoding="utf-8") as _f:
    json.dump(_FIXTURE, _f)

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def team_block(sid):
    txt = prompt._provider_role({"id": sid}, {}, {}) or ""
    i = txt.find("## Your team")
    if i < 0:
        return ""
    j = txt.find("## Your workspace", i)
    return txt[i:j] if j >= 0 else txt[i:]


a_aid, a_scope, a_members, a_direct, a_system = prompt.org_roster("architect")
t_aid, t_scope, t_members, t_direct, t_system = prompt.org_roster("telegram")

check("A1 both resolve a non-empty roster", bool(a_members) and bool(t_members),
      (a_members, t_members))
check("A2 the twin reads the Architect's scope root", t_scope == a_scope, (a_scope, t_scope))
check("A3 the rosters are IDENTICAL, member by member", t_members == a_members,
      (a_members, t_members))
check("A4 the direct-report sets are IDENTICAL", t_direct == a_direct)
check("A5 both are system sessions (Architect + Telegram twin)",
      a_system is True and t_system is True)
check("A6 the twin's roster does not list itself or the scope root",
      t_aid not in t_members and t_scope not in t_members)
check("A7 the twin's team block is the Architect's block, byte for byte",
      bool(a_members) and team_block("architect") == team_block("telegram"))
check("A8 the twin is told dispatch reaches ANY agent",
      "reaches ANY agent" in team_block("telegram"))
check("A9 the twin is NOT told 'DIRECT reports ONLY'",
      "DIRECT reports ONLY" not in team_block("telegram"))
check("A10 the Architect is told the same ANY-agent rule",
      "reaches ANY agent" in team_block("architect"))

# The permission gate was already whole-org for both; pin it so the prompt and
# the gate cannot drift apart again.
for m in t_members:
    ok_t, _ = architect.can_delegate("telegram", m)
    ok_a, _ = architect.can_delegate("architect", m)
    check("B can_delegate both -> %s" % m, ok_t is True and ok_a is True)
check("C session_has_access identical (both True)",
      architect.session_has_access("telegram") is True
      and architect.session_has_access("architect") is True)
# `_provider_role` is keyed by SESSION id, so resolve a roster A-id to its
# session before asking it for a team block (A59 owns A60/A61).
_sess_of = {r.get("id"): r.get("session")
            for r in _ag.REGISTRY.list().get("agents", [])}
_normal_blocks = [team_block(_sess_of[m]) for m in a_members if _sess_of.get(m)]
check("D a normal agent is NOT widened to the whole org",
      bool(_normal_blocks)
      and any("DIRECT reports ONLY" in b for b in _normal_blocks)
      and not any("reaches ANY agent" in b for b in _normal_blocks),
      "no normal agent rendered a DIRECT-reports block")
check("E the twin's block carries the live org, not a stale copy",
      "rebuilt from live state every turn" in team_block("telegram"))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
