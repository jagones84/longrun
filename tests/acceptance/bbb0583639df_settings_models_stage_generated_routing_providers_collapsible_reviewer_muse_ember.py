#!/usr/bin/env python3
"""bbb0583639df — settings models stage generated routing providers collapsible reviewer muse ember

WHY: Settings > Models hardcoded two routing pickers (Compaction/summarizer,
Architect) and left the other 8 routing roles with no picker; the routing
table below duplicated the model column with only 2 of 10 roles read-only;
the Providers card could not be collapsed; the reviewer ran glm-5.3.

Contract locked here:
  * config/routing.yaml reviewer.model == openrouter:meta/muse-ember, and it
    differs from every producing role (chat/agent/subagent/architect) and
    from the providers default (specular to 74cf68917061);
  * the Models list is GENERATED from the effective roles of
    GET /api/routing (no hardcoded role list / no static role pickers in
    index.html), writes via POST /api/routing, and its subtitle declares
    the ONE live file (config/routing.local.yaml) as the write target;
  * non-routing stages (Turn verifier, Deep-search, Embedding, Re-ranker)
    are rows IN that same grid — loadRouting moves them in and removes
    the old "Other model stages" group header (2026-12-16: ONE list);
  * the generic routing table is the Config-panel backup surface
    (settings.py routes it to panel "config"); no "Default models"
    second list exists on the Models panel;
  * a collapse toggle scoped to the providers section (providers.yaml)
    exists, persists in localStorage, default open.

Run: python3 tests/acceptance/bbb0583639df_settings_models_stage_generated_routing_providers_collapsible_reviewer_muse_ember.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


def _role_models(text):
    """roles.<name>.model from routing.yaml, by indentation (no yaml dep)."""
    out, role = {}, None
    in_roles = False
    for line in text.splitlines():
        if re.match(r"^roles:\s*$", line):
            in_roles = True
            continue
        if in_roles:
            m = re.match(r"^  ([A-Za-z0-9_]+):\s*$", line)
            if m:
                role = m.group(1)
                continue
            m = re.match(r"^    model:\s*(\S+)\s*$", line)
            if m and role:
                out[role] = m.group(1)
                continue
            if re.match(r"^\S", line):
                in_roles = False
    return out


routing_txt = _read("config/routing.yaml")
models = _role_models(routing_txt)
EXPECTED_ROLES = ["chat", "agent", "subagent", "summarizer", "team_lead",
                  "team_member", "architect", "generate", "reviewer", "optimizer",
                  # 2026-12-21: the DECISION role (Jev-like shadow scorers,
                  # model/decision_source.py) is one more row of this list.
                  "decision"]
# 2027-01-01: `663e606f` added the VISION role (`openrouter:google/gemini-3.8-flash`,
# used by `step_kinds.vision` in the difficulty router) — 12 rows now, and
# pin 27ad9b4700d3 §D/E asserts it exists with a gemini model.
EXPECTED_ROLES += ["vision"]
check("A0 routing.yaml still declares the 12 effective roles",
      sorted(models) == sorted(EXPECTED_ROLES), sorted(models))
rev = models.get("reviewer")
check("A1 reviewer.model == openrouter:meta/muse-ember",
      rev == "openrouter:meta/muse-ember", rev)
for r in ("chat", "agent", "subagent", "architect"):
    check("A2 reviewer != producing role %s" % r,
          rev and models.get(r) != rev, "%s=%r" % (r, models.get(r)))
prov = _read("config/providers.yaml")
m = re.search(r"^default:\s*(\S+)\s*$", prov, re.M)
check("A3 reviewer != providers default",
      bool(m) and rev != m.group(1), m.group(1) if m else None)
check("A4 reviewer is not a :free or muse-spark variant",
      bool(rev) and ":free" not in rev and "muse-spark" not in rev, rev)

index = _read("webui/index.html")
js17 = _read("webui/assets/app/17-settings-window.js")
js12 = _read("webui/assets/app/12-settings.js")

check("B1 index.html has the generated role-grid host, no static role pickers",
      'id="roleModelGrid"' in index
      and 'id="compactionModel"' not in index
      and 'id="architectModel"' not in index)
check("B2 loadRouting generates one picker per role from GET /api/routing roles",
      "roleModelGrid" in js17 and "/api/routing" in js17
      and re.search(r"Object\.(keys|entries)\(\s*roles\s*\)", js17) is not None)
check("B3 no hardcoded 10-role list in index.html or the settings JS",
      not any(re.search(p, src) for p in
              (r'"chat"\s*,\s*"agent"\s*,\s*"subagent"',
               r"'chat'\s*,\s*'agent'\s*,\s*'subagent'")
              for src in (index, js17, js12)))
check("B4 generated picker writes via POST /api/routing (generic role writer)",
      "saveRoleModel" in js17
      and re.search(r'api\("POST",\s*"/api/routing"', js17) is not None)
check("B5 section subtitle declares the ONE live file as the write target",
      "config/routing.local.yaml" in index and "one list" in index.lower()
      and "routing.overlay.yaml" not in index)
check("B6 non-routing stages are rows IN the one grid (group header removed)",
      "otherModelStages" in js17 and "grid.appendChild" in js17
      and "otherStagesSec" in js17 and 'id="tvModel"' in index)

check("C1 routing table is the Config-panel backup, not a Models list",
      'sec["panel"] = "config"' in _read("src/longrun/core/settings.py")
      and '"Default models"' not in js12)
check("C2 routing table: model pointer for EVERY row (no per-role condition)",
      "set in Settings \u25b8 Models" in js12
      and "RT_PICKER_OWNED[r.name]" not in js12)

check("D1 providers collapse toggle exists and is scoped to providers",
      ("toggleProvidersCard" in index or "providers" in js12)
      and "sf_set_collapsed_providers" in (index + js17 + js12))
check("D2 providers collapse is implemented for the providers.yaml section",
      "providers.yaml" in js12 and "sf_set_collapsed_providers" in js12)
check("D3 providers collapse persists via localStorage",
      re.search(r"localStorage\.(get|set)Item\(\"sf_set_collapsed_providers\"",
                 js12 + js17) is not None)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
