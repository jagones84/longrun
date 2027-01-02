#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (schema discipline and narration sentence live in the system prompt) — pins wording/structure/call-shape in agent; drift reddens it with the behaviour intact
"""0eccc55cb0b0 — schema discipline and narration sentence live in the system prompt

WHY: in 30k real tool results the model's red calls come from calling
tools whose schema it never fetched (`job.create` with `{"aim": "placeholder"}`
-> "at least one worker agent required", `todo.update` done with no `sources`),
and the answer channel carries 2% of streamed chars (think 907k vs answer 18k:
models leave `content` empty during tool loops) — so cards show no narration.
The operator ordered (2026-12-15): fetch the schema before the first call,
never placeholder args; write one prose sentence before each tool call.

Run: python3 tests/acceptance/0eccc55cb0b0_schema_discipline_and_narration_sentence_live_in_the_system_prompt.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


src = open(os.path.join(REPO, "src", "longrun", "agent", "prompts.py"),
           encoding="utf-8").read()

check("A1 schema discipline names the lookup",
      "fetch its schema first" in src)
check("A2 no placeholder args",
      "never placeholder args" in src)
check("A3 covers job.create/batch/evolve",
      "`job.create`/`batch`/`evolve.*`" in src)
check("B1 narration sentence per call",
      "No tool call without ONE short prose sentence" in src)
check("B2 one-form-only wording without losing dedupe context",
      "the card narration" in src)
# The two lines stay terse: the tool-map rule (1518b5dbfb7f G1, <=200 chars)
# is what keeps the prompt budget from being eaten in this section.
lines = [ln for ln in src.splitlines()
         if "schema first, never placeholder args" in ln
         or "short prose sentence before it" in ln]
check("C1 both lines present", len(lines) == 2, str(len(lines)))
check("C2 both lines <=200 chars", all(len(ln) <= 202 for ln in lines),
      str([len(ln) for ln in lines]))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
