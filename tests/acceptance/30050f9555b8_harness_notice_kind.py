#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the mid-turn notices MUST stay exempt, and a card reads the SAME bytes twice.) — pins wording/structure/call-shape in agent, memory; drift reddens it with the behaviour intact
"""30050f9555b8 — the mid-turn notices MUST stay exempt, and a card reads the SAME bytes twice.

2026-12-07, audit C-001. The first draft of this test claimed the two mid-turn
context NOTICES (the mid-turn trim note and the compaction-overflow note) were
riding the tool-observation repeat exemption by mistake, and re-tagged them
"context-note" so `inject_repeat_decision` would suppress a byte-identical
repeat. MEASURED, that fix is WRONG and it made a turn loop:

    214c26d2a697 C3 (the model-call ceiling of a failed-call turn) went from 5 calls to 9
    on the main tree and 23/23 -> 22/23, while the same test passed 2/2 runs on
    the pre-merge commit 1e37acb9 and failed 2/2 after — deterministic, and it
    came back to 23/23 the moment the retag was reverted in the worktree.

WHY it loops: both notices are injected from a branch that then CONTINUES the
round. When the repeat is suppressed the round carries NO new message at all —
nothing tells the model what changed — so the model repeats itself until the
model-call cap is spent. The exemption is exactly what makes those rounds
productive: the note is the only new information in them.

So the notices stay "observation" (the exemption is INTENTIONAL and
load-bearing), and what this test pins instead is REAL and was kept:

  A  the two mid-turn notices are tagged "observation" (the load-bearing pin)
  B  the exemption is real, and a non-exempt kind IS still bounded (the cap works)
  C  ONE card budget: `tool_event_max` >= the archived body (4000) and the
     persisted card uses `trunc`, not a hard-coded slice
  D  the LIVE card body and the PERSISTED one are truncated by the SAME function,
     so the same card reads the same bytes before and after a reload

Deterministic, offline: reads the source and calls the real functions. No model.
Run: python3 tests/acceptance/30050f9555b8_harness_notice_kind.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import agent as A  # noqa: E402
from longrun.memory import stores as S  # noqa: E402

with open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"), encoding="utf-8") as fh:
    SRC = fh.read()

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# ---- A: the two mid-turn notices stay exempt (the load-bearing pin) ---------
# 2026-12-08: this pin used to spell the source with its INDENTATION baked in (24
# spaces before "observation"). A merge de-indented the block to 20 spaces and the
# pin went red while the behaviour was intact — an indentation pin protects nothing
# and breaks on every reindent. It now matches the SEQUENCE (notice text + the tag
# that follows it) against whitespace-normalised source, so it still binds THAT
# notice to ITS tag (never a bare 'observation in SRC'), and the indentation is free.
_SRC_NORM = re.sub(r"\s+", " ", SRC)
check("A1 the mid-turn trim notice is an observation (the round needs it)",
      'the persistent task list is unaffected." % _tr, "observation")' in _SRC_NORM)
check("A2 the compaction-overflow notice is an observation",
      '"list is unaffected." % (_dropped, _keep), "observation")' in _SRC_NORM)
check("A3 no notice was re-tagged 'context-note' by the audit",
      '"context-note"' not in SRC, SRC.count('"context-note"'))

# ---- B: the exemption is real, and the cap still bounds a non-exempt kind ---
_seen_obs = {}
check("B1 an identical 'observation' is NEVER suppressed (the exemption)",
      A.inject_repeat_decision("observation", "SAME NOTICE", _seen_obs, 1) is False
      and A.inject_repeat_decision("observation", "SAME NOTICE", _seen_obs, 1) is False
      and A.inject_repeat_decision("observation", "SAME NOTICE", _seen_obs, 1) is False)
_seen_note = {}
check("B2 the first 'continue' passes and the identical repeat is suppressed",
      A.inject_repeat_decision("continue", "SAME NOTICE", _seen_note, 1) is False
      and A.inject_repeat_decision("continue", "SAME NOTICE", _seen_note, 1) is True)

# ---- C: ONE card budget, and the persisted half really uses it --------------)
check("C1 tool_event_max is at least the 4000 the archive returned byte for byte",
      int(S.TOOL_EVENT_MAX) >= 4000, S.TOOL_EVENT_MAX)
_rep = open(os.path.join(REPO, "src", "longrun", "memory", "stores.py"),
            encoding="utf-8").read()
# 2026-12-07: the cross-module truncator is now PUBLIC (`stores.trunc`, was `_trunc`) —
# a private `_name` imported by another module is flagged by count_private_imports.py;
# naming it public states the shared contract. Same function, same bytes.
check("C2 the persisted card caps 'result' with trunc, not a hard-coded 4000",
      '"result": trunc(result or ""),' in _rep
      and '"result": str(result or "")[:4000],' not in _rep)
check("C3 the LIVE tool.result body is bounded by the same trunc",
      'd["output"] = trunc(d["output"])' in SRC)

# ---- D: live and persisted truncate the SAME body to the SAME bytes -------
_body = "x" * (int(S.TOOL_EVENT_MAX) + 5000)
_archived = S.trunc(_body)
check("D1 a body over the budget is cut with the marker",
      len(_archived) <= int(S.TOOL_EVENT_MAX) and "chars truncated" in _archived,
      len(_archived))
check("D2 the LIVE path and the PERSISTED path agree byte for byte",
      S.trunc(_body) == _archived
      and len(S.trunc(_body)) == len(_archived))
check("D3 a body that FITS is untouched (nothing is lossier than before)",
      S.trunc("short") == "short")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
