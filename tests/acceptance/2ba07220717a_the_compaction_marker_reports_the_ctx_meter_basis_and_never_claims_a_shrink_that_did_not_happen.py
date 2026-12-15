#!/usr/bin/env python3
"""2ba07220717a — the compaction marker reports the ctx-meter basis and never
claims a shrink that did not happen.

WHY: the operator reads one of two numbers as wrong because they were measured on
different scales. `context_usage()` — the composer ring, /api/context and the
auto-compact trigger — counts the EFFECTIVE prompt: system prompt + the per-turn
injection (`user_turn_context`: task list + memory index) + transcript.
`compact_session()` reported `input_tokens -> tokens_after`, the TRANSCRIPT alone,
so one event showed two irreconcilable numbers (`ctx 66% / 173854` above
`114029 -> 8659`) and a manual compaction that folded nothing (1 -> 1 messages)
still wrote a record and a chat marker claiming it had compacted.

This pin reads the shipped source as text (no server, no model call): it asserts
the BASIS of the reported pair, that the same helper the meter uses produces the
extra block, that the record carries `shrank`, and that the trigger sentence is
conditional on a real reduction.
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
API = os.path.join(REPO, "src", "longrun", "core", "httpapi.py")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


with open(API, encoding="utf-8") as fh:
    SRC = fh.read()

# The compaction report lives between the stats update and the record write; the
# meter (`context_usage`) is earlier in the same file. Slice from the first
# `prompt_tokens_before` so every assertion below reads the REAL code region.
i = SRC.find('stats["prompt_tokens_before"]')
REPORT = SRC[max(0, i - 700):i + 6000] if i >= 0 else ""

# ---- A. the reported pair is the METER's basis, not the transcript alone -----
check("A1 prompt_tokens_before sums system + turn-context + transcript",
      re.search(r'stats\["prompt_tokens_before"\]\s*=\s*\(_sysp_tokens\s*\+\s*_extra_tokens',
                REPORT) is not None)
check("A2 prompt_tokens_after uses the SAME three parts",
      re.search(r'stats\["prompt_tokens_after"\]\s*=\s*\(_sysp_tokens\s*\+\s*_extra_tokens',
                REPORT) is not None)
check("A3 the extra block comes from the ONE helper the meter uses",
      "user_turn_context(" in REPORT,
      "a second formula for the per-turn injection is the defect")
check("A4 the transcript pair is still the input (no re-derivation)",
      'int(stats.get("input_tokens")' in REPORT
      and 'int(stats.get("tokens_after")' in REPORT)
check("A5 the parts are exposed for the reader",
      'stats["turn_context_tokens"]' in REPORT and 'stats["system_tokens"]' in REPORT)

# ---- B. the durable record carries the meter pair AND the honest flag -------
check("B1 tokens_before is the prompt pair, not input_tokens",
      'stats["tokens_before"] = int(stats["prompt_tokens_before"])' in REPORT)
check("B2 the record writes tokens_after from prompt_tokens_after",
      '"tokens_after": int(stats["prompt_tokens_after"])' in REPORT)
check("B3 the record carries shrank", '"shrank": _shrank' in REPORT)
check("B4 shrank is a REAL comparison, not a constant",
      re.search(r'_shrank = stats\["prompt_tokens_after"\] < stats\["prompt_tokens_before"\]',
                REPORT) is not None)

# ---- C. the marker: same pair, and the claim only when it really shrank ----
MARK = SRC[i:] if i >= 0 else ""
check("C1 the marker renders prompt_tokens_before/after",
      '_short_tokens(stats.get("prompt_tokens_before"))' in MARK
      and '_short_tokens(stats.get("prompt_tokens_after"))' in MARK)
check("C2 it no longer renders the transcript-only input_tokens pair",
      '_short_tokens(stats.get("input_tokens"))' not in MARK)
_HELPER = SRC[SRC.find("def _fold_cause"):SRC.find("def _fold_cause") + 1800]
check("C3 the trigger sentence is conditional on _shrank",
      "_fold_cause(_shrank," in MARK
      and re.search(r'if shrank:\s*\n\s*return \("The oldest turns were merged into the leading summary ',
                    _HELPER) is not None)
check("C4 a fold that did not shrink says so in words",
      "did not shrink the prompt" in _HELPER)

# ---- D. no field of /api/context was renamed -------------------------------
for field in ('"tokens_used"', '"pct"', '"system_tokens"', '"transcript_tokens"',
              '"compacted_tokens"', '"over_threshold"', '"over_budget"', '"budget_tokens"'):
    check("D %s still declared" % field, field in SRC)

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
