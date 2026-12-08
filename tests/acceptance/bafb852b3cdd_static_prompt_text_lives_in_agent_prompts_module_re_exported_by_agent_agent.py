#!/usr/bin/env python3
"""bafb852b3cdd — static prompt text lives in agent/prompts.py, re-exported by agent.agent

WHY: the 12 static prompt constants were defined INSIDE `agent/agent.py` (a 10k-line
logic module), so the prompt text could only be read by scrolling through the agent
loop, and the section registry had to reach into that module to render a section.
Measured before the split: `agent.py` 10188 lines, of which 578 were pure prompt
DATA (SYSTEM_PROMPT + RULES_POLICY + the eight policies + PMCP/PLANNER/CHAT_TOOL).
After the split `agent.py` is 9611 lines and the data has ONE home.

The split must not change what the model reads, so this test pins BOTH halves:
  A. the text lives in `longrun.agent.prompts` — 12 module-level string constants,
     zero imports at module scope (pure data, no side effect),
  B. `longrun.agent.agent` re-exports every one of them as the SAME object, so
     `model/prompt.py` (`_STATIC_ATTRS`), `core/server.py` and the tests keep
     importing them from the module they always did,
  C. `agent.py` no longer ASSIGNS any of them (a second assignment would be a
     second home, and the two would drift),
  D. the section registry still resolves each static section through the constant
     it names, and `render_sections` still contains the text.

Run: python3 tests/acceptance/bafb852b3cdd_static_prompt_text_lives_in_agent_prompts_module_re_exported_by_agent_agent.py
"""
import ast
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []

NAMES = ("SYSTEM_PROMPT", "PMCP_PROMPT", "RULES_POLICY", "PLANNER_PROMPT",
         "MEMORY_POLICY", "SKILLS_POLICY", "CHAT_TOOL_PROMPT", "TASK_POLICY",
         "VERIFY_POLICY", "HONESTY_POLICY", "SECURITY_POLICY",
         "ENGINEERING_POLICY")

AGENT_PY = os.path.join(REPO, "src/longrun/agent/agent.py")
PROMPTS_PY = os.path.join(REPO, "src/longrun/agent/prompts.py")


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# ---------------------------------------------------------------- A. the home
check("A1 src/longrun/agent/prompts.py exists", os.path.isfile(PROMPTS_PY))

_ptree = ast.parse(open(PROMPTS_PY, encoding="utf-8").read()) if os.path.isfile(PROMPTS_PY) else None
_assigns = {}
_imports = []
if _ptree is not None:
    for node in _ptree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 \
                and isinstance(node.targets[0], ast.Name):
            _assigns[node.targets[0].id] = node
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            _imports.append(node)

check("A2 prompts.py assigns all 12 constants",
      sorted(_assigns) == sorted(NAMES),
      "missing=%s extra=%s" % (sorted(set(NAMES) - set(_assigns)),
                               sorted(set(_assigns) - set(NAMES))))
check("A3 prompts.py is PURE DATA — no import at module scope",
      not _imports, [getattr(i, "module", None) or "import" for i in _imports])

_constant_strings = all(
    isinstance(n.value, ast.Constant) and isinstance(n.value.value, str)
    for n in _assigns.values())
check("A4 every constant is a single string literal", _constant_strings)

# ------------------------------------------- B. the re-export from agent.agent
from longrun.agent import agent as agent_mod  # noqa: E402
from longrun.agent import prompts as prompts_mod  # noqa: E402

_same = [n for n in NAMES
         if getattr(agent_mod, n, None) is getattr(prompts_mod, n, None)]
check("B1 agent.agent re-exports all 12 as the SAME object",
      len(_same) == len(NAMES),
      "not identical/shared: %s" % sorted(set(NAMES) - set(_same)))
_typed = [n for n in NAMES
          if isinstance(getattr(prompts_mod, n, None), str)
          and getattr(prompts_mod, n).strip()]
check("B2 all 12 are non-empty strings", len(_typed) == len(NAMES),
      "empty/missing: %s" % sorted(set(NAMES) - set(_typed)))

# -------------------------------------------- C. agent.py no longer ASSIGNS them
_source = open(AGENT_PY, encoding="utf-8").read()
_atree = ast.parse(_source)
_still_assigned = []
for node in _atree.body:
    if isinstance(node, ast.Assign) and len(node.targets) == 1 \
            and isinstance(node.targets[0], ast.Name) \
            and node.targets[0].id in NAMES:
        _still_assigned.append(node.targets[0].id)
check("C1 agent.py assigns NONE of the 12 (one home only)",
      not _still_assigned, _still_assigned)

# ------------------------------- D. the section registry still resolves the text
from longrun.model import prompt as prompt_mod  # noqa: E402


_stat_attrs = prompt_mod._STATIC_ATTRS
check("D1 every static section id maps to one of the moved constants",
      all(v in NAMES for v in _stat_attrs.values()),
      {k: v for k, v in _stat_attrs.items() if v not in NAMES})

_texts = prompt_mod.section_texts()
_present = [sid for sid, attr in _stat_attrs.items()
            if getattr(prompts_mod, attr, "") and
            getattr(prompts_mod, attr)[:200] in (_texts.get(sid) or "")]
check("D2 each static section's text appears in its rendered section",
      len(_present) == len(_stat_attrs),
      "not rendered: %s" % sorted(set(_stat_attrs) - set(_present)))

_rendered = prompt_mod.render_sections()
check("D3 the assembled prompt carries RULES_POLICY and the honesty contract",
      prompts_mod.RULES_POLICY[:200] in _rendered
      and prompts_mod.HONESTY_POLICY[:200] in _rendered)
check("D4 the assembled prompt is not dominated by duplication",
      _rendered.count(prompts_mod.HONESTY_POLICY) == 1,
      "honesty contract appears %d times" % _rendered.count(prompts_mod.HONESTY_POLICY))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
