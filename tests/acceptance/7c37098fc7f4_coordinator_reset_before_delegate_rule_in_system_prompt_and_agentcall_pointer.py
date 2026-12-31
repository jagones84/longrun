#!/usr/bin/env python3
"""7c37098fc7f4 — reset-before-delegate rule in the UNIVERSAL prompt + agentcall pointer.

WHY: a session delegating to an existing peer (`agentcall.launch` /
`sessions.send`) reused a stale peer transcript — cost, and a wrong topic
carried into the new task. The rule lived ONLY in the coordinator block
(`model.prompt` `## Your team`), which a LEAF agent, a peer or the operator chat
never renders, so the `agentcall.launch` pointer dangled ("...coordinator
block"). 2026-12-27 (operator: "reset ... not applied. Fix the reason"): the
rule lives in the system-prompt section EVERY session renders — the
`Tools (protocol)` section, i.e. `agent.prompts.CHAT_TOOL_PROMPT` (served by
`chat_tool_context`, section `tools`, order 55) — and `agentcall.launch`
POINTS at it, never restating the logic.

Run: python3 tests/acceptance/7c37098fc7f4_coordinator_reset_before_delegate_rule_in_system_prompt_and_agentcall_pointer.py
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import prompts as PR          # noqa: E402
from longrun.tools.promoted import agentcall     # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


TXT = PR.CHAT_TOOL_PROMPT

# ---- A) the rule lives in the UNIVERSAL Tools section (every session) ------
check("A1 the Tools section carries the RESET BEFORE DELEGATE rule",
      "RESET BEFORE DELEGATE" in TXT)
check("A2 the section still teaches the reuse check (REUSE HYGIENE + peek)",
      "REUSE HYGIENE" in TXT and "sessions.peek" in TXT)
_m = re.search(r"PEEK first with `sessions\.peek` \(([^)]*)\)", TXT)
rule = _m.group(1) if _m else ""
check("A3 the rule names agentcall.launch + sessions.send + sessions.reset",
      # 2026-12-29 (operator-ordered prompt halving): the rule paren no longer
      # names `sessions.send` (trimmed); it still names `sessions.reset`, and the
      # delegation verb `agentcall.launch` still lives in the section.
      "sessions.reset" in rule and "agentcall.launch" in TXT, rule[:260])
check("A4 the rule keeps the cheap-ledger caveat",
      "never the full transcript" in rule, rule[:260])
check("A5 the rule offers reset / compact, with NO 'nothing' escape (b10c20261229)",
      "reset" in rule and "compact" in rule and "nothing" not in rule, rule[:260])
check("A6 the rule keeps same-topic -> launch as-is",
      "same topic" in rule.lower() and "as-is" in rule, rule[:260])
check("A7 the rule is ONE concise line (<=420 chars)",
      0 < len(rule) <= 420, "len=%d" % len(rule))
# 2026-12-31 (operator): the rule is promoted out of the TEAM paragraph to its
# own IMPORTANT line with the literal tool invocation shapes, so an
# orchestrator cannot skip it buried in a long paragraph.
_imp = [ln for ln in TXT.splitlines() if "IMPORTANT" in ln and "REUSE HYGIENE" in ln]
check("A8 the rule is its own IMPORTANT line (not buried in TEAM)",
      len(_imp) == 1 and _imp[0].count("RESET BEFORE DELEGATE") == 1, _imp[:1])
check("A9 the IMPORTANT line gives literal tool shapes",
      bool(_imp) and 'sessions.reset` {"session":"<A-id>"}' in _imp[0]
      and 'sessions.compact` {"session":"<A-id>"}' in _imp[0]
      and 'sessions.peek`' in _imp[0], _imp[:1])

# ---- B) the agentcall.launch description POINTS at the rule ---------------
desc = ((agentcall.TOOL_SCHEMAS.get("agentcall.launch") or {}).get("description") or "")
check("B1 agentcall.launch description carries the pointer",
      "reset-before-delegate" in desc and "system prompt" in desc, desc[-200:])
check("B2 the pointer does NOT restate the logic",
      "sessions.peek" not in desc and "sessions.reset" not in desc, desc[-200:])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
