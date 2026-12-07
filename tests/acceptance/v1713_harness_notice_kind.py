#!/usr/bin/env python3
"""v1713 — a harness NOTICE must not ride the tool-observation repeat exemption.

Audit C-001 (2026-12-07): the two mid-turn context NOTICES were injected with
`kind="observation"`. `inject_repeat_decision` EXEMPTS "observation" (a tool
payload is data the model must see), so a byte-identical notice was re-injected
every round while the condition persisted — the per-turn repeat cap could never
bound it. The notices are harness bookkeeping, not a payload: tag them
"context-note" so the cap covers them.

  A  the two mid-turn notices carry a kind that is NOT exempt (source pin)
  B  the exemption is real: an identical "observation" is never suppressed
  C  ... while an identical "context-note" IS suppressed after the cap
  D  a genuine tool payload is STILL "observation" (nothing was re-tagged)

Deterministic, offline: reads the source and calls the decision function. No model.
Run: python3 tests/acceptance/v1713_harness_notice_kind.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import agent as A  # noqa: E402

with open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"), encoding="utf-8") as fh:
    SRC = fh.read()

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# ---- A: the two notices are tagged "context-note", not "observation" ---------
check("A1 the mid-turn trim notice is a context-note",
      'the persistent task list is unaffected." % _tr,\n'
      '                        "context-note")' in SRC)
check("A2 the overflow notice is a context-note",
      '"list is unaffected." % (_dropped, _keep), "context-note")' in SRC)
check("A3 the old observation-tagged notices are gone",
      'unaffected." % (_dropped, _keep), "observation")' not in SRC
      and '"context-note")' in SRC, SRC.count('"context-note")'))

# ---- B/C: the exemption is exactly why the retag matters ---------------------
_seen_obs = {}
check("B1 an identical 'observation' is NEVER suppressed (the exemption)",
      A.inject_repeat_decision("observation", "SAME NOTICE", _seen_obs, 1) is False
      and A.inject_repeat_decision("observation", "SAME NOTICE", _seen_obs, 1) is False
      and A.inject_repeat_decision("observation", "SAME NOTICE", _seen_obs, 1) is False)
_seen_note = {}
check("C1 the FIRST context-note passes",
      A.inject_repeat_decision("context-note", "SAME NOTICE", _seen_note, 1) is False)
check("C2 the identical repeat is suppressed (the cap now applies)",
      A.inject_repeat_decision("context-note", "SAME NOTICE", _seen_note, 1) is True)

# ---- D: real tool payloads were NOT re-tagged ---------------------------------
check("D1 the tool observation still carries kind 'observation'",
      '_inject(note, "observation")' in SRC
      and '_inject(obs, "observation")' in SRC)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
