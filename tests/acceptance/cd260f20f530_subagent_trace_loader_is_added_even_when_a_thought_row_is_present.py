#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (subagent trace loader is added even when a thought row is present) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""cd260f20f530 — subagent trace loader is added even when a thought row is present

WHY (operator 2026-12-13, measured regression from the one-thread-style merge):
every prose row now comes from the shared `_proseFold` (`details.think`), so a
child that has only emitted a Thought already has a `details.think` in its kid
rail. The `_subTrace` guard briefly also matched `details.think`, so the
"Subagent activity" loader was never added and the whole nested journal
(Listed, Command executed, Wrote +A -D, Read, self.tools) stayed invisible.
Prose rows are not tool rows: only real tool rows (`.toolcard`,
`details.subgroup`) may skip the loader.

Run: python3 tests/acceptance/cd260f20f530_subagent_trace_loader_is_added_even_when_a_thought_row_is_present.py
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


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as fh:
        return fh.read()


CARDS = _read("webui", "assets", "app", "04-toolcards.js")

m = re.search(r"function _subTrace\(card, runId\) \{(.*?)\n\}",
              CARDS, re.DOTALL)
check("A0 _subTrace exists", bool(m), "function missing")
guard = ""
if m:
    gm = re.search(r'if \(kids\.querySelector\("([^"]+)"\)\) return;',
                   m.group(1))
    guard = gm.group(1) if gm else ""
    check("A1 the guard still skips when live TOOL rows exist",
          ".toolcard" in guard and "details.subgroup" in guard,
          "guard=" + guard)
    check("A2 the guard ignores prose rows (details.think)",
          "details.think" not in guard,
          "guard still matches details.think: " + guard)
check("A3 _subProse still emits the shared thought row",
      'function _subProse(st, text, cls)' in CARDS
      and "_proseFold(" in CARDS[CARDS.find("function _subProse("):],
      "child prose no longer shares the builder")
check("A4 the loader row is still added when the rail is prose-only",
      'det.className = "subtrace"' in CARDS
      and "Subagent activity" in CARDS,
      "subtrace loader markup missing")
check("A5 no second prose markup was reintroduced for the child",
      '"subprose-fold"' not in CARDS
      and "'subprose-fold'" not in CARDS,
      "subprose markup is back")

failed = [i for i, ok in enumerate(RESULTS) if not ok]
print("\n%d/%d checks passed" % (len(RESULTS) - len(failed), len(RESULTS)))
sys.exit(1 if failed else 0)
