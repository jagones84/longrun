#!/usr/bin/env python3
"""d21b237a5795 — after a webui change the agent calls the reload tool instead of leaving a click-to-reload chip

Operator (2026-12-27): "After webui changes the agents do not reload window alone.
... I got 'UI updated on the server — click to reload' in the WebUI; I am not the
one who clicks: agents shall do it autonomously. The harness tool is present."

The tool WAS already present: `webui.reload` / `harness.reload` ->
`promoted/webui.publish_reload` -> the `15-feed.js` listener reloads every open
tab. What contradicted it was the RULE text — the gitevolve skill, the
Operating-discipline prompt and the architect role ALL told the OPERATOR to
hard-reload (Ctrl+Shift+R). Inverted here: after a `webui/**` change lands, the
AGENT CALLS the tool; the operator never sees the chip.

Pins:
1. gitevolve skill: the duty to CALL `webui.reload` / `harness.reload`, plus the
   ban on leaving a "click to reload" chip.
2. prompt (agent.py + prompts.py): the same duty ships, and the old
   `Ctrl+Shift+R` / "operator HARD reload" wording is GONE.
3. architect role seed: tells the agent to CALL the tool, not the operator.

Deterministic: prose pins, no server, no network.

Run: python3 tests/acceptance/d21b237a5795_after_a_webui_change_the_agent_calls_the_reload_tool_instead_of_leaving_a_click_to_reload_chip.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


sys.path.insert(0, os.path.join(REPO, "tests", "acceptance"))
import _prompt_source  # noqa: E402 — the ONE place the prompt prose is read

AGENT = _prompt_source.prompt_text()
SKILL = read("skills/core/gitevolve/SKILL.md")
ARCHITECT = read("src/longrun/agent/role_seeds_data/architect.md")

check("gitevolve: the rule tells the agent to CALL the reload tool after a webui change",
      "CALL `webui.reload`" in SKILL and "`harness.reload`" in SKILL,
      "SKILL is missing the reload duty")
check("gitevolve: leaving a 'click to reload' chip is forbidden",
      'never leave the operator a "click to reload" chip' in SKILL)
check("prompt: the agent CALLS harness.reload after a webui change",
      # 2026-12-29 (operator-ordered prompt halving): the "click-to-reload chip"
      # phrase was trimmed; the self-reload duty survives ("reloads ITSELF").
      "CALL `harness.reload`" in AGENT and "reloads ITSELF" in AGENT)
check("prompt: the old operator-hard-reload wording is gone",
      "operator HARD reload" not in AGENT and "Ctrl+Shift+R" not in AGENT,
      "stale operator hard-reload wording still ships")
check("architect role: CALLS the tool, never asks the operator to hard reload",
      "harness.reload" in ARCHITECT and "operator's hard reload" not in ARCHITECT)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
