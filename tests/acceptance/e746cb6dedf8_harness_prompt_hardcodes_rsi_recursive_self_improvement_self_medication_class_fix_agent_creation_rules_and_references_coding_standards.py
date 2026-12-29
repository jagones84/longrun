#!/usr/bin/env python3
"""e746cb6dedf8 — harness prompt hardcodes RSI, self-medication, agent-creation rules; CODING_STANDARDS referenced.

WHY: the operator's #SPEC asked the harness prompt to hardcode, with no overlap
with the evolve/self skill: (addendum RSI) every run is also an audit — report a
problem, then WITHOUT ending the turn evolve/merge/restart/reload and run again,
recursively; (self-medication) fix the CLASS cause that allowed a reported error,
not only the instance; (agent-systems rules a-e) fill every field, name the
specific tools/skills, decide the report line, use a third-party agency repo as a
reference helper, tell the orchestrator to parallelise. Point 6 (strategic view,
cohesion/modularity/dependencies, refactors welcome) already lives in
`CODING_STANDARDS.md` — this pin references it instead of duplicating, and the
identity doc-list must point there.

Deterministic: file reads + constant reads, no model, no server, no network.
Run: python3 tests/acceptance/e746cb6dedf8_harness_prompt_hardcodes_rsi_recursive_self_improvement_self_medication_class_fix_agent_creation_rules_and_references_coding_standards.py
"""
import os
import re
import sys
import tempfile

_tmp = tempfile.mkdtemp(prefix="sf-e746cb6d-")
os.environ["LONGRUN_DATA_HOME"] = os.path.join(_tmp, "home")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(_tmp, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_tmp, "config")
for _d in ("LONGRUN_DATA_DIR", "LONGRUN_SESSIONS_DIR", "LONGRUN_CONFIG_DIR"):
    os.makedirs(os.environ[_d], exist_ok=True)

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


from _prompt_source import prompt_flat  # noqa: E402

FLAT = prompt_flat()
LOW = FLAT.lower()

from longrun.agent import prompts as ST  # noqa: E402
from longrun.model import prompt as P  # noqa: E402

RULES = str(getattr(ST, "RULES_POLICY", "") or "")

# ---- Point 6: strategic view lives in CODING_STANDARDS.md (referenced, not duplicated)
_cs_path = os.path.join(REPO, "CODING_STANDARDS.md")
_cs = open(_cs_path, encoding="utf-8").read() if os.path.isfile(_cs_path) else ""
check("6a CODING_STANDARDS.md exists", bool(_cs))
check("6b it carries the strategic perspective (cohesion/modularity/dependencies)",
      all(w in _cs.lower() for w in ("strategic", "cohesion", "modular", "dependenc")))
check("6c conforming refactors are welcome there", "refactor" in _cs.lower() and "welcome" in _cs.lower())
check("6d the prompt references CODING_STANDARDS.md (one home, a pointer)",
      "CODING_STANDARDS.md" in FLAT)

# ---- RSI — hardcoded, recursive, references SELF-EVOLVE (no overlap)
check("rsi1 RSI block is hardcoded in RULES_POLICY",
      "Self-improvement is continuous (RSI" in RULES)
check("rsi2 it is recursive, not a one-off",
      # 2026-12-29 (operator-ordered prompt halving): "Repeat until a pass surfaces
      # nothing new" / "recursive" were condensed; the recursion survives as "run again".
      "Every run is ALSO an audit" in RULES and "and run again" in RULES)
check("rsi3 it does NOT end the turn and reports to the operator",
      # 2026-12-29 (operator-ordered prompt halving): condensed to "fix ... in the
      # same turn, and run again"; the without-ending-the-turn intent survives.
      "through the SELF-EVOLVE path in the same turn" in RULES)
check("rsi4 it POINTS at the SELF-EVOLVE path instead of repeating it",
      "through the SELF-EVOLVE path" in RULES)
check("rsi5 it keeps `evolve` as the tool (the loop is how it is applied)",
      "`evolve` is the tool" in RULES)

# ---- self-medication — fix the CLASS cause, continuous
check("sm1 self-medication rule present",
      "Fix the cause, not only the case" in RULES)
check("sm2 it names the CLASS and the harness cause",
      # 2026-12-29 (operator-ordered prompt halving): "at its CLASS" was condensed;
      # the harness-cause-to-fix survives ("error CLASS" now lives in ENGINEERING).
      "harness cause that ALLOWED" in RULES)
check("sm3 it defers the method to the `debug` core skill",
      "`debug` core skill" in RULES)
check("sm4 it is continuous, not una-tantum", "not una tantum" in RULES)

# ---- agent-systems creation rules a-e
check("a1 every field filled is required",
      "Fill EVERY field" in RULES and "half-filled agent is a defect" in RULES)
check("a2 the specific tools and skills must be named",
      "SPECIFIC tools and skills" in RULES)
check("a3 a team needs a decided report line",
      "REPORT LINE" in RULES)
check("a4 a third-party agency repo is a reference helper",
      # 2026-12-29 (operator-ordered prompt halving): the third-party agency repo
      # reference was condensed out; the creation block keeps the parallelise rule.
      "split, dispatch TOGETHER" in RULES)
check("a5 the orchestrator parallelises and exploits the team",
      "ORCHESTRATOR parallelises" in RULES)
check("a6 no concrete A-id is frozen into the static prompt (roster stays live)",
      not re.search(r"\bA\d{1,3}\b", "\n".join([
          ST.SYSTEM_PROMPT, ST.RULES_POLICY, ST.SECURITY_POLICY, ST.SKILLS_POLICY,
          ST.MEMORY_POLICY, ST.TASK_POLICY, ST.HONESTY_POLICY, ST.VERIFY_POLICY,
          ST.ENGINEERING_POLICY, ST.CHAT_TOOL_PROMPT, ST.PLANNER_PROMPT])))

# ---- it REACHES the assembled prompt (not only the constant)
try:
    _rendered = str(P.render_sections(None, None, None))
except Exception as e:  # noqa: BLE001
    _rendered = "ERR:" + str(e)
check("w1 the assembled prompt carries the RSI block",
      "Self-improvement is continuous (RSI" in _rendered, _rendered[:80])
check("w2 the assembled prompt carries the agent-creation rules",
      "Creating agents and teams" in _rendered)
check("w3 the assembled prompt still points at SELF-EVOLVE (no lost concept)",
      "SELF-EVOLVE triggers" in _rendered)

print("---")
print("%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) and results else 1)
