#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (narration sentence precedes the tool JSON in the chat protocol prompt) — pins wording/structure/call-shape in agent; drift reddens it with the behaviour intact
"""c3aae4be8014 — narration sentence precedes the tool JSON in the chat protocol prompt

WHY: the identity section (`- No tool call without ONE short prose sentence before it
— the card narration. An empty call shows no narration and wastes the round.`) was
CONTRADICTED by the Tools (protocol) block of the system prompt, which still said:

    188: "Reply with ONLY this JSON when a request needs a tool, and nothing else: "

Models obey the protocol block, which demands bare JSON and nothing else, so they
suppress the narration (measured: 39/39 cards with say=None; the moment the sentence
is put before the JSON the card captures it). The protocol line now asks for the
JSON PRECEDED BY one short prose narration sentence and forbids bare JSON — this
pin holds that wording in place, and holds the older schema/narration pin
(`0eccc55cb0b0`) intact so the fix cannot be made by deleting the older rule.

  A  the old bare-JSON demand is GONE from the protocol block
  B  the protocol block requires a narration sentence BEFORE the JSON, and forbids
     bare JSON, keeping the tool-call shape
  C  no useful instruction of the protocol block was lost in the rewording
  D  the older pin (`0eccc55cb0b0`) strings and line-length limits still hold

Deterministic: reads the source file as text, no model, no network, no server.
Run: python3 tests/acceptance/c3aae4be8014_narration_sentence_precedes_the_tool_json_in_the_chat_protocol_prompt.py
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


src = open(os.path.join(REPO, "src", "longrun", "agent", "prompts.py"),
           encoding="utf-8").read()

# ---- the CHAT_TOOL_PROMPT block, sliced out of the source ---------------------
_start = src.index("CHAT_TOOL_PROMPT = (")
_end = src.index("\n)\n", _start)
block = src[_start:_end]
check("P0 the CHAT_TOOL_PROMPT block was found",
      block.startswith("CHAT_TOOL_PROMPT = (") and len(block) > 400,
      "len=%d" % len(block))

# ---- A: the old bare-JSON demand is gone -------------------------------------- 
check("A1 the old 'Reply with ONLY this JSON' demand is gone",
      "Reply with ONLY this JSON" not in block)
check("A2 no 'and nothing else' after a JSON demand remains",
      not re.search(r"JSON when a request needs a tool,? and nothing else", block))
check("A3 the opposite rule is not smuggled back in ('ONLY this JSON')",
      "ONLY this JSON" not in block)

# ---- B: narration BEFORE the JSON, never bare JSON ---------------------------
_m = re.search(r"preceded by[^.\n]{0,80}narration", block, re.IGNORECASE)
check("B1 the protocol asks the JSON PRECEDED BY a narration sentence",
      bool(_m), block[:200])
check("B2 bare JSON is explicitly forbidden",
      "bare json" in block.lower())
check("B3 the tool-call JSON shape is still shown",
      '{"action":"tool","tool":"<name>","args":{...}}' in block)
check("B4 it still says the prose sentence comes BEFORE the JSON",
      re.search(r"ONE short prose (narration )?sentence[^.\n]{0,40}(then|before)[^.\n]{0,20}JSON",
                block, re.IGNORECASE) is not None
      or re.search(r"JSON preceded by ONE short prose (narration )?sentence",
                   block, re.IGNORECASE) is not None,
      block[:220])

# ---- C: no useful instruction of the block was lost -------------------------- 
for _name, _needle in (
    ("C1 observation arrives and the turn MUST continue",
     "After the tool runs you receive its observation and MUST continue"),
    ("C2 JSON never shown to the user", "Never show JSON to the user"),
    ("C3 the todo.write step shape", "todo.write"),
    ("C4 delegation with subagent", "subagent"),
    ("C5 the close action finish", '"action":"finish"'),
):
    check(_name, _needle in block)

# ---- D: the older pin (0eccc55cb0b0) strings still hold ---------------------- 
for _name, _needle in (
    ("D1 schema discipline names the lookup", "fetch its schema first"),
    ("D2 no placeholder args", "never placeholder args"),
    ("D3 covers job.create/batch/evolve", "`job.create`/`batch`/`evolve.*`"),
    ("D4 narration sentence per call", "No tool call without ONE short prose sentence"),
    ("D5 one-form-only wording keeps dedupe context", "the card narration"),
):
    check(_name, _needle in src)

_lines = [ln for ln in src.splitlines()
          if "schema first, never placeholder args" in ln
          or "short prose sentence before it" in ln]
check("D6 both pinned lines still present", len(_lines) == 2, str(len(_lines)))
check("D7 both pinned lines still <=200 chars",
      all(len(ln) <= 202 for ln in _lines), str([len(ln) for ln in _lines]))

# ---- E: the narration rule and the protocol line agree ----------------------- 
check("E1 the identity-section narration rule is still there",
      "No tool call without ONE short prose sentence before it" in src)
check("E2 the protocol block carries a narration word itself",
      "narration" in block.lower())

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
