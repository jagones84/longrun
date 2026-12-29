#!/usr/bin/env python3
"""e8dbaa6eebdf — graph-engineering core skill + prompt wiring (spec Ch5)

WHY: the operator spec (Spec-addendum-2) demands a CORE `graph-engineering`
skill to create agents/teams (all fields filled, report line decided, third-party
agency repos used as reference), a MANDATORY prompt reference to it, the rule
that every substantive codebase change passes `evolve.review`, and the
system-prompt token budget declared on the prompt's first line AND enforced.
None were tracked. This pin locks all four homes and enforces the budget.

Deterministic: file reads + the pure `prompts` module + an ISOLATED prompt
assembly, no model, no server.
Run: python3 tests/acceptance/e8dbaa6eebdf_*.py
"""
import atexit
import os
import shutil
import sys
import tempfile

_tmp = tempfile.mkdtemp(prefix="sf-e8dbaa6e-")
atexit.register(lambda: shutil.rmtree(_tmp, ignore_errors=True))
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_tmp, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(_tmp, "events.db")
for _d in ("cfg", "sessions"):
    os.makedirs(os.path.join(_tmp, _d), exist_ok=True)

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail and not ok else ""))


def read(rel):
    p = os.path.join(REPO, rel)
    return open(p, encoding="utf-8").read() if os.path.isfile(p) else ""


# --- A. the core skill exists and carries the required content ----------------
ge = read("skills/core/graph-engineering/SKILL.md")
low = ge.lower()
check("A1 graph-engineering core skill exists", bool(ge))
check("A2 frontmatter name is graph-engineering", "name: graph-engineering" in ge)
check("A3 it is a tracked longrun core skill (origin: longrun)", "origin: longrun" in ge)
check("A4 agent fields are enumerated (name/role/prompt/reports_to/trigger/model)",
      all(w in ge for w in ("name", "role", "prompt", "reports_to", "trigger", "model")))
check("A5 team fields are enumerated (members/description)",
      "members" in low and "description" in low)
check("A6 the report line / organigram is the chart",
      "reports_to" in ge and "organigram" in low)
check("A7 orchestrator agents orchestrate + parallelise, never do the task",
      "orchestrat" in low and "parallelis" in low)
check("A8 third-party agency-agents clone is the role reference",
      "agency-agents" in low)
check("A9 named tools: agent.create / team.create / graph.plan",
      "agent.create" in ge and "team.create" in ge and "graph.plan" in ge)
check("A10 workspace resolution is stated (explicit > manager > home)",
      "resolution order" in low and "workspace" in low)

# --- B/C. the prompt rules, scoped to the section that OWNS them --------------
from longrun.agent import prompts as P  # noqa: E402

RULES = P.RULES_POLICY
ENG = P.ENGINEERING_POLICY
check("B1 the agent/team creation rule (RULES_POLICY) references the skill",
      "graph-engineering" in RULES)
check("B2 it says to load the skill before creating ANY agent or team",
      "creating ANY agent or team" in RULES)
check("B3 the creation rule names the third-party agency reference",
      "agency-agents" in RULES)
check("C1 ENGINEERING_POLICY states the evolve.review rule for codebase changes",
      "evolve.review" in ENG and "codebase change" in ENG)

# --- D. the budget is declared on the FIRST line AND enforced ------------------
first = P.SYSTEM_PROMPT.splitlines()[0]
check("D1 the prompt's first line declares the token budget",
      first.startswith("Budget:") and "15000 tokens" in first, first[:80])
try:
    from longrun.harness.checks.skill_prune import estimate_tokens  # noqa: E402
    from longrun.core import httpapi  # noqa: E402
    plain = {"id": "sess-e8dbaa6e", "workspace": _tmp, "messages": [],
             "tool_cards": [], "injects": []}
    sp = httpapi.chat_system_prompt(plain)
    tok = estimate_tokens(sp)
except Exception as e:  # noqa: BLE001
    sp, tok = "ERR:" + str(e), -1
check("D2 the assembled prompt is actually under the declared 15k-token budget",
      0 < tok <= 15000, "tokens=%s chars=%d" % (tok, len(sp)))

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
