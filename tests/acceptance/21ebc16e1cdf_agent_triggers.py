#!/usr/bin/env python3
"""21ebc16e1cdf — agent WHEN-TO-CALL triggers (TRAE "Create Agent" parity).

2026-12-06 (operator): the TRAE "Create Agent" panel has a dedicated "When to
Call" field; Longrun needed the same FORMAL trigger on both agent kinds, through
the SAME backend the WebUI already uses (single truth, no parallel doors):

  A  SUBAGENT ROLES  `roles.<name>.trigger` in config/subagents.yaml with a
     `role_trigger()` reader; `merge_roles` must NEVER drop it (a panel edit of
     the brief keeps the trigger, like the I-1 tools scope)
  B  SHIPPED ROLES   the four bundled roles carry a one-sentence trigger
  C  PROMPT ROUTER   the `subagents` prompt section lists every role with its
     WHEN line (fallback: head of the brief) so the caller delegates by trigger
  D  TEAM AGENTS     `AgentRegistry.designate(trigger=…)` persists and clears;
     the manager's `delegation_section` shows "call when: …" per report;
     `agent.create`/`agent.update` schemas expose `trigger`
  E  SMART GENERATE  surfaces `subagent.trigger` + `agent.trigger` exist with
     gatherers; `subagent.new` asks for trigger + a hard `tools` scope; the
     `_subagent` gatherer ships the neighbours' triggers and the real tool
     catalogue
  F  ACCESS          a role with NO `tools` key stays unrestricted (inherits the
     parent's grant) — subagents keep full tool/skill access unless scoped

Deterministic: isolated state, no network, no server, no model.

Run: python3 tests/acceptance/21ebc16e1cdf_agent_triggers.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="v1688-")
for _key in ("CONFIG_DIR", "SESSIONS_DIR", "GRAPH_DIR", "EDITS_DIR",
             "RUNS_DIR", "DATA_DIR", "THREADS_DIR", "COSTS_DIR", "MEMORY_DIR"):
    os.environ["LONGRUN_" + _key] = os.path.join(TMP, _key)
    os.makedirs(os.environ["LONGRUN_" + _key], exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_TEAMS_FILE"] = os.path.join(TMP, "teams.json")

# A/C: a DETERMINISTIC roles fixture (the shipped yaml is checked separately).
_FIX = os.path.join(TMP, "subagents.yaml")
with open(_FIX, "w", encoding="utf-8") as _fh:
    _fh.write(
        "version: '1'\n"
        "roles:\n"
        "  reviewer:\n"
        "    brief: Audit code for correctness and risks.\n"
        "    trigger: Use proactively for code audits and diff reviews.\n"
        "    tools: [fs.read, grep.search]\n"
        "  coder: Implement a small, self-contained code change.\n")
os.environ["LONGRUN_SUBAGENTS_CFG"] = _FIX

sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import subagent as sub                     # noqa: E402
from longrun.agent import agents as agents_mod                # noqa: E402
from longrun.agent import architect as arch                   # noqa: E402
from longrun.model import prompt as prompt_mod                # noqa: E402
from longrun.gen import surfaces as surfaces_mod              # noqa: E402
from longrun.gen import generate as gen_mod                   # noqa: E402

try:
    import yaml
except Exception:  # noqa: BLE001
    yaml = None

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" — " + detail) if detail and not ok else ""))


# A — role_trigger reader + merge_roles preservation
check("A1 role_trigger reads the dict trigger",
      sub.role_trigger("reviewer") == "Use proactively for code audits and diff reviews.")
check("A2 role_trigger of a string role is empty", sub.role_trigger("coder") == "")
merged = sub.merge_roles({"reviewer": {"brief": "b", "trigger": "t", "tools": ["fs.read"]}},
                         {"reviewer": "new brief"})
check("A3 merge_roles: a brief-only edit keeps trigger + tools",
      isinstance(merged.get("reviewer"), dict)
      and merged["reviewer"].get("trigger") == "t"
      and merged["reviewer"].get("tools") == ["fs.read"]
      and merged["reviewer"].get("brief") == "new brief", repr(merged))
merged2 = sub.merge_roles({}, {"x": {"brief": "b", "trigger": "tt"}})
check("A4 merge_roles: a dict role passes trigger through",
      merged2["x"].get("trigger") == "tt", repr(merged2))

# B — the shipped roles carry a trigger
_ship = open(os.path.join(REPO, "config", "subagents.yaml"), encoding="utf-8").read()
if yaml:
    _roles = (yaml.safe_load(_ship) or {}).get("roles") or {}
    check("B1 every shipped role has a non-empty trigger",
          all(isinstance(v, dict) and str(v.get("trigger") or "").strip()
              for v in _roles.values()) and len(_roles) >= 3,
          repr({k: (v if isinstance(v, str) else v.get("trigger")) for k, v in _roles.items()}))
else:
    check("B1 shipped yaml mentions trigger", '"trigger"' in _ship or "trigger:" in _ship)

# C — the subagents prompt section
sec = prompt_mod._provider_subagents(None, None, None)
check("C1 section lists the role with its WHEN line",
      "## Subagent roles" in sec and "`reviewer`" in sec
      and "Use proactively for code audits" in sec, sec[:200])
check("C2 a role without trigger falls back to its brief head",
      "`coder`" in sec and "Implement a small, self-contained" in sec, sec[:300])
check("C3 section id registered in SECTIONS",
      any(s["id"] == "subagents" for s in prompt_mod.SECTIONS))
check("C4 section registered in _PROVIDERS",
      "subagents" in prompt_mod._PROVIDERS)
sub.load_cfg(reload=True)
_saved = sub.load_cfg._cache
sub.load_cfg._cache = {"roles": {}}
check("C5 no roles -> no section", prompt_mod._provider_subagents(None, None, None) == "")
sub.load_cfg._cache = _saved

# D — team agents: designate + delegation_section + tool schemas
mgr = agents_mod.REGISTRY.designate(None or "sid-mgr-1", name="Boss", kind="team")
rep = agents_mod.REGISTRY.designate(
    "sid-rep-1", name="Worker", kind="team", reports_to=mgr["agent"]["id"],
    trigger="Use for API design and schema changes.")
check("D1 designate persists the trigger",
      rep["agent"].get("trigger") == "Use for API design and schema changes.",
      repr(rep))
got = agents_mod.REGISTRY.get("sid-rep-1") or {}
check("D2 the stored record carries the trigger", got.get("trigger")
      == "Use for API design and schema changes.", repr(got))
text = arch.delegation_section({"id": "sid-mgr-1"})
check("D3 the manager's delegation section shows call-when",
      "call when: Use for API design and schema changes." in text, text[-400:])
agents_mod.REGISTRY.designate("sid-rep-1", trigger="")
got2 = agents_mod.REGISTRY.get("sid-rep-1") or {}
check("D4 trigger '' clears it", not got2.get("trigger"), repr(got2))
sch_c = arch.TOOL_SCHEMAS["agent.create"]["properties"]
sch_u = arch.TOOL_SCHEMAS["agent.update"]["properties"]
check("D5 agent.create exposes trigger", "trigger" in sch_c)
check("D6 agent.update exposes trigger", "trigger" in sch_u)

# E — smart-generate surfaces + gatherer context
s_trig = surfaces_mod.resolve("subagent.trigger")
a_trig = surfaces_mod.resolve("agent.trigger")
check("E1 subagent.trigger surface exists", s_trig is not None and s_trig.kind == "generate")
check("E2 agent.trigger surface exists", a_trig is not None and a_trig.kind == "generate")
s_new = surfaces_mod.resolve("subagent.new")
check("E3 subagent.new asks for trigger + tools",
      '"trigger"' in s_new.system and '"tools"' in s_new.system)
ctx = gen_mod.context_for(s_new, {"role": "reviewer"})
check("E4 gatherer ships neighbour triggers + real tool catalogue",
      ctx.get("triggers", {}).get("reviewer") and bool(ctx.get("available_tools")),
      repr(ctx.keys()))
check("E5 agent.trigger gatherer resolves", isinstance(gen_mod.context_for(a_trig, {}), dict))

# F — access: a role without `tools` stays unrestricted
check("F1 role without tools is unrestricted", sub.role_tools("coder") is None)
eff, _ = sub.bind_authority(None, sub.role_tools("coder"))
check("F2 unrestricted parent + unscoped role -> unrestricted child", eff is None)
eff2, _ = sub.bind_authority(["fs.read"], None)
check("F3 unscoped role under a scoped parent inherits the parent grant",
      eff2 == ["fs.read"], repr(eff2))

# G — the TEAM roster carries the trigger too (2026-12-10: a boss reading its
# team, not just the org subtree, gets the same delegation-router line)
agents_mod.REGISTRY.designate("sid-rep-1",
                              trigger="Use for API design and schema changes.")
from longrun.orchestrate import orchestration as orch_mod  # noqa: E402
_prow = orch_mod._member_row(agents_mod.REGISTRY, rep["agent"]["id"])
check("G1 team member row carries the trigger",
      _prow.get("trigger") == "Use for API design and schema changes.",
      repr(_prow))

# H — every edit door reaches the trigger (2026-12-10: architect tool,
# telegram twin (system access) and the team's ✨ draft button)
_h_team = None
try:
    from longrun.orchestrate import teams as teams_mod  # noqa: E402
    _ht = teams_mod.REGISTRY.create("Probe Team")
    _h_team = (_ht.get("team") or {}).get("id")
    if _h_team:
        teams_mod.REGISTRY.add_member(_h_team, rep["agent"]["id"])
except Exception:  # noqa: BLE001
    pass
rep2 = agents_mod.REGISTRY.designate(
    "sid-rep-2", name="Worker2", kind="team", reports_to=mgr["agent"]["id"],
    trigger="Use for docs and changelog edits.")
_ctx = gen_mod.context_for(a_trig, {"agent": "sid-rep-1"})
check("H1 ✨ context carries the current trigger",
      "API design and schema changes" in str((_ctx.get("agent") or {}).get("trigger")),
      repr(_ctx.get("agent")))
check("H2 ✨ context names the team",
      "Probe Team" in str(_ctx.get("teams")), repr(_ctx.get("teams")))
check("H3 ✨ context lists the sibling trigger",
      "docs and changelog" in str(_ctx.get("sibling_triggers")),
      repr(_ctx.get("sibling_triggers")))
_up = arch._agent_update({"agent": "sid-rep-1",
                          "trigger": "Use for API reviews."})
check("H4 agent.update edits the trigger alone",
      _up.get("ok") and (agents_mod.REGISTRY.get("sid-rep-1") or {}).get("trigger")
      == "Use for API reviews.", repr(_up))
_empty = arch._agent_update({"agent": "sid-rep-1"})
check("H5 the empty-update error names trigger",
      "trigger" in str(_empty.get("error") or ""), repr(_empty))
check("H6 the telegram twin holds exclusive-tool access",
      arch.session_has_access(arch.TELEGRAM_SESSION_ID) is True)

print("RESULT %d/%d" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
