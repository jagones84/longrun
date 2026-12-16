#!/usr/bin/env python3
"""6cf591e70335 — a generated ROLE.md also SUGGESTS the skill groups it can use.

Operator (2026-12-16): *"the automatic team agent generation button, in the ROLE.md,
shall also suggest the best skills groups he can use (available from skills, each
tool), so the updating agent of the agent's team looks at available skills and
suggests a subset as suggested (but not only the ones strictly necessary)"*.

Measured defect: the `agent.role` prompt already promised a closing line
'Preferred tools/skills: …' *"picked from the available list in the context"* —
and the `_agent` gatherer sent NO list at all, so the line could only be invented.
The automate-with-Architect Teamorg path had the same hole: its snapshot carried
teams, agents and ROLE.md heads, and nothing about the installed skills.

The group IS the category on disk (`skills/<category>/<name>/`), so the writer
picks a SUBSET of real groups instead of enumerating ~450 skill names.

Deterministic: temp dirs, no model, no network, no server.
Run: python3 tests/acceptance/6cf591e70335_role_md_generation_suggests_the_skill_groups_from_the_installed_skills_library.py
"""
import json
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TMP = tempfile.mkdtemp(prefix="rolegrp-")
SK = os.path.join(TMP, "skills")
for _cat, _names in (("dev", ["api-design", "repo-workflow", "debug-loop"]),
                     ("security", ["redteam", "audit-kit"]),
                     ("ops", ["restart-service"])):
    for _n in _names:
        _d = os.path.join(SK, _cat, _n)
        os.makedirs(_d, exist_ok=True)
        with open(os.path.join(_d, "SKILL.md"), "w", encoding="utf-8") as _f:
            _f.write("---\nname: %s\ndescription: %s skill\n---\nbody\n" % (_n, _cat))

for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "ROLES_DIR", "DB", "COSTS_DIR",
           "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "WORKSPACES_ROOT", "GOALS_DIR",
           "AGENTS_FILE", "TEAMS_FILE", "JOBS_FILE"):
    val = os.path.join(TMP, _k.lower() + (".json" if _k.endswith("_FILE") else ""))
    if not _k.endswith("_FILE") and _k != "DB":
        os.makedirs(val, exist_ok=True)
    os.environ["LONGRUN_" + _k] = val
os.environ["LONGRUN_SKILLS_DIR"] = SK
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, cond, detail=""):
    ok = bool(cond)
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


from longrun.memory import skills as SKM                      # noqa: E402
from longrun.gen import generate as GEN                        # noqa: E402
from longrun.gen import surfaces as S                          # noqa: E402
from longrun.agent import agents as AG                         # noqa: E402
from longrun.agent import architect as LRA                     # noqa: E402
from longrun.orchestrate import roles as ROLES                  # noqa: E402

# ============================================================================
# A — the helper: ONE skill_groups() that groups the INSTALLED library
# ============================================================================
groups = SKM.skill_groups()
by_name = {g["name"]: g for g in groups}
check("A1 every installed category is a group, biggest first",
      sorted(by_name) == ["dev", "ops", "security"]
      and groups[0]["name"] == "dev" and groups[0]["count"] == 3, groups)
check("A2 a group carries its real skill NAMES (examples), not an invented label",
      by_name["dev"]["examples"] == ["api-design", "debug-loop"]
      and by_name["security"]["examples"] == ["audit-kit", "redteam"], by_name)
check("A3 the whole list stays small (a subset chooser, not the 450-name catalogue)",
      len(json.dumps(groups, ensure_ascii=False)) < 2600
      and all(len(g["examples"]) <= 2 for g in groups))

# ============================================================================
# B — the per-agent ROLE.md ✨ really RECEIVES the groups
# ============================================================================
AG.REGISTRY.designate("s-dev", name="Dev Lead", role="backend-lead")
ROLES.write("s-dev", "You own the API surface.\n")
CTX = GEN.context_for(S.SURFACES["agent.role"], {"agent": "s-dev"})
check("B1 the agent.role gatherer ships `skill_groups` (the list it promised)",
      isinstance(CTX.get("skill_groups"), list) and len(CTX["skill_groups"]) == 3,
      [g.get("name") for g in (CTX.get("skill_groups") or [])])
check("B2 the identity context is untouched by the addition",
      (CTX.get("agent") or {}).get("name") == "Dev Lead"
      and "current_prompt" in CTX and CTX.get("teammates") == [])

# the prompt the model is actually handed must NAME that key
_um = GEN._user_message(S.SURFACES["agent.role"], CTX, "", "")
check("B3 the prompt binds the closing line to the `skill_groups` key in the context",
      "skill_groups" in S.SURFACES["agent.role"].system
      and "'Preferred tools/skills: …'" in S.SURFACES["agent.role"].system)
check("B4 it asks for a SUBSET, advisory, not only the strictly necessary ones",
      "SUBSET" in S.SURFACES["agent.role"].system
      and "advisory guidance" in S.SURFACES["agent.role"].system
      and "never a restriction" in S.SURFACES["agent.role"].system)
check("B5 the serialized user message stays VALID JSON (bounded_json, never a slice)",
      isinstance(json.loads(_um.split("\n")[1]), dict) and "dev" in _um)

# ============================================================================
# C — the automate-with-Architect Teamorg snapshot carries the same groups
# ============================================================================
snap = LRA._teamorg_snapshot({"team_scope": "ALL", "scope_agents": []})
blob = json.dumps({k: v for k, v in snap.items() if k not in ("ok", "stdout")},
                  ensure_ascii=False, default=str)
check("C1 the Teamorg snapshot ships `skill_groups`",
      sorted(g["name"] for g in (snap.get("skill_groups") or []))
      == ["dev", "ops", "security"], snap.get("skill_groups"))
check("C2 the snapshot still serializes to VALID JSON inside the budget",
      isinstance(json.loads(blob), dict) and len(blob) <= LRA.AUTOMATE_SNAPSHOT_MAX_CHARS,
      "%d/%d" % (len(blob), LRA.AUTOMATE_SNAPSHOT_MAX_CHARS))

# under budget pressure the ADVISORY list is the first thing dropped, and the
# snapshot stays parseable. The budget is DERIVED from the measured size: a fixed
# number larger than the snapshot never exercises the fallback chain at all.
_group_cost = len(json.dumps(snap.get("skill_groups") or [], ensure_ascii=False)) + 20
squeezed = LRA._teamorg_snapshot({"team_scope": "ALL", "scope_agents": []},
                                  budget=max(200, len(blob) - _group_cost))
sq_blob = json.dumps(squeezed, ensure_ascii=False, default=str)
check("C3 under pressure the advisory list is dropped, the JSON stays whole",
      "skill_groups" in snap
      and isinstance(json.loads(sq_blob), dict) and "skill_groups" not in squeezed,
      "budget=%d bytes=%d keys=%s" % (max(200, len(blob) - _group_cost), len(sq_blob),
                                      sorted(squeezed)))

# ============================================================================
# D — the Teamorg prompt tells the writer to suggest the groups
# ============================================================================
block = S.SECTION_PROMPTS["teamorg"]
check("D1 the Teamorg prompt names `skill_groups` and the advisory closing line",
      "skill_groups" in block and "'Suggested skills: <group>, <group>'" in block)
check("D2 it asks for a SUBSET, never the whole catalogue, and never an invented name",
      "SUBSET of the groups" in block
      and "not the whole catalogue" in block
      and "Never invent a group name" in block)
check("D3 the earlier rules survive in order (nothing was displaced)",
      all(s in block for s in ("1. SCOPE", "2. PROMPTS", "4. EVERY FIELD FILLED",
                               "5. BUDGET", "6. SUGGESTED SKILLS"))
      and block.index("5. BUDGET") < block.index("6. SUGGESTED SKILLS"))

# a snapshot with NO skills installed degrades cleanly (no empty key, no crash)
_orig = SKM.skill_groups
SKM.skill_groups = lambda *a, **k: []
try:
    bare = LRA._teamorg_snapshot({"team_scope": "ALL", "scope_agents": []})
    bare_ctx = GEN.context_for(S.SURFACES["agent.role"], {"agent": "s-dev"})
finally:
    SKM.skill_groups = _orig
check("D4 an empty library adds NO key and never breaks the run",
      "skill_groups" not in bare and "skill_groups" not in bare_ctx,
      sorted(bare_ctx))

shutil.rmtree(TMP, ignore_errors=True)
print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
