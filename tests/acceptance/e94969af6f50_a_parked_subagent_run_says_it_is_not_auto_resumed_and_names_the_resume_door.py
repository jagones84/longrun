#!/usr/bin/env python3
"""e94969af6f50 — a parked subagent run says it is NOT auto-resumed and names the resume door.

WHY (measured 2026-12-29): every `harness.restart` parks the in-flight subagent
runs (`termination="parked"`). The old summary promised "the work resumes after
the restart" but NOTHING re-enters a parked run after boot (only the chat-turn
goal path resumes) — three children of one session died that way and the parent
re-dispatched from scratch. The parked text and the verdict must now tell the
truth and hand over the ONE call that continues the thread.

Deterministic: source pins + a real `_verdict` call, no model, no server.
Run: python3 tests/acceptance/e94969af6f50_a_parked_subagent_run_says_it_is_not_auto_resumed_and_names_the_resume_door.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail and not ok else ""))


api = open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"), encoding="utf-8").read()
sub = open(os.path.join(REPO, "src", "longrun", "agent", "subagent.py"), encoding="utf-8").read()

check("A1 the parked summary no longer promises an automatic resume",
      "the work resumes after the restart" not in api)
check("A2 the parked summary says it is NOT resumed automatically",
      "NOT resumed automatically" in api)
check("A3 the parked summary names subagent.resume",
      "subagent.resume" in api)

from longrun.agent import subagent as S  # noqa: E402
ok, err = S._verdict({"status": "done", "termination": "parked"})
check("B1 a parked result is still NOT a success", ok is False, ok)
check("B2 the verdict says the record keeps the history",
      "record keeps the history" in err, err)
check("B3 the verdict names subagent.resume", "subagent.resume" in err, err)
check("B4 the verdict still names the restart (not 'truncated')",
      "parked" in err and "truncated" not in err, err)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) and RESULTS else 1)
