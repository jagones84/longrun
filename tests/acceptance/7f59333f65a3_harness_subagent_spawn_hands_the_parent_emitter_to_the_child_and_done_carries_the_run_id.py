#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (harness subagent spawn hands the parent emitter to the child) — pins wording/structure/call-shape in agent, src/longrun/agent; drift reddens it with the behaviour intact
"""7f59333f65a3 — harness subagent spawn hands the parent emitter to the child

WHY (operator 2026-12-13: see the child MID-through, inputs before outputs):
a subagent launched by a harness action (`{"action": "subagent", ...}`, not
the `subagent` registry tool) spawned with no emitter and no session, so EVERY
child frame travelled the bare publish path with no session — and the WebUI
drops sessionless frames. Nothing painted live: no input cards, no outputs,
no Thought. The fix hands `spawn` the caller's emitter (and session), so the
child frames carry the parent session exactly like a registry delegation.
`subagent.done` also carries the child run id now (the loader needs it), and
`subagent.start` carries the role (the anchor card names it).

Run: python3 tests/acceptance/7f59333f65a3_harness_subagent_spawn_hands_the_parent_emitter_to_the_child_and_done_carries_the_run_id.py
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


AGENT = _read("src", "longrun", "agent", "agent.py")
SUB = _read("src", "longrun", "agent", "subagent.py")

m = re.search(r"def apply_agent_action\(act, run_id=None, session=None, on_event=None\):", AGENT)
check("A1 the harness action accepts the caller emitter", bool(m),
      "apply_agent_action has no on_event param")
check("A2 the subagent branch hands the emitter (and session) to spawn",
      "on_event=on_event" in AGENT and "session=session" in AGENT,
      "spawn call passes neither")
check("A3 the loop passes its own emitter into the action",
      "apply_agent_action(act, run_id=trace.id, on_event=on_event)" in AGENT,
      "call site passes no emitter")
check("B1 subagent.start carries the child run id and role",
      re.search(r'_tagged\("subagent\.start", parent=parent_run_id, run_id=st\.id,',
                SUB) is not None and "role=role" in SUB,
      "start frame names neither")
check("B2 subagent.done carries the child run id",
      re.search(r'_tagged\("subagent\.done", parent=parent_run_id, run_id=st\.id,',
                SUB) is not None,
      "done frame carries no run_id")

failed = [i for i, ok in enumerate(RESULTS) if not ok]
print("\n%d/%d checks passed" % (len(RESULTS) - len(failed), len(RESULTS)))
sys.exit(1 if failed else 0)
