#!/usr/bin/env python3
"""7f3a91c4e2b8 — the WIP badge's `alive` is the RUNTIME, never the reader's own file.

Defect this pins (measured 2026-12-08 on Experimental-Refactor 682803fc): the
Commit Graph drew "A1 - architect - working" on two worktrees while the operator
was looking at an IDLE harness. The panel was right about the registry (both trees
belong to session `architect`) and wrong about the liveness.

Root cause, `repogit.worktree_wip`:

    alive = sid in alive_sids
    if not alive:
        sf = os.path.join(SESSIONS_DIR, sid + ".json")
        alive = bool(os.path.exists(sf) and (now - os.path.getmtime(sf)) < _WT_ALIVE_TTL)

`alive_sids` IS the runtime answer (in-flight turns, from `events.active_sessions()`),
and `active_sessions()` was correctly EMPTY. The fallback then re-answered the question
from the session FILE — which the reading turn itself keeps fresh, because asking is
what writes it. A reader can therefore never observe itself as idle: the probe creates
the very evidence it measures. A1 is the worst case (it orchestrates, so its session
file is always warm) but the bug is general: any session that opens the Source panel
sees itself "working".

Invariants pinned here:
  * an EMPTY runtime answer means NOBODY is working — the mtime must not resurrect it;
  * the mtime is a fallback ONLY for a reader that CANNOT see the runtime (alive_sids
    is None), so the table still works with the service down;
  * `agent_id` names the agent whenever the registry knows the session (A82 case: the
    session `probe-abort` resolves to `A82`, so a worktree it owns would be attributed
    to the agent, not lost).

Deterministic, no server, no network.
Run: python3 tests/acceptance/7f3a91c4e2b8_wip_alive_is_the_runtime_not_the_file_of_the_reader.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import repogit as G  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


def read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


SRC = read("src/longrun/core/repogit.py")
_w0 = SRC.find("def worktree_wip(")
_w1 = SRC.find("\ndef ", _w0 + 1)
WIP = SRC[_w0:_w1]
_r0 = SRC.find("def worktrees_report(")
_r1 = SRC.find("\ndef worktree_wip(", _r0 + 1)
REPORT = SRC[_r0:_r1]

# --- 1. the runtime answer is AUTHORITATIVE ---------------------------------
check("worktree_wip exists with the alive_sids seam",
      "def worktree_wip(repo, alive_sids=None, deadline=None):" in SRC)
# The rule lives in the ONE helper both callers use (`_alive_for`): `saw_runtime` True
# means the runtime SPOKE (even when it said "nobody"), so the file may not override.
HELPER = SRC[SRC.find("def _alive_for("):]
HELPER = HELPER[:HELPER.find("\ndef ", 10)]
check("_alive_for: the runtime wins when it spoke (even empty)",
      "def _alive_for(" in SRC and "if saw_runtime:\n        return sid in (alive_sids or set())" in HELPER,
      "the helper is the one place the decision can live")
check("worktree_wip delegates to the helper with saw_runtime",
      "_alive_for(" in WIP and "saw_runtime=_saw_runtime" in WIP)
check("worktrees_report delegates to the same helper",
      "_alive_for(" in REPORT and "saw_runtime=_saw_runtime" in REPORT)

# --- 2. the mtime fallback SURVIVES (the table must work with the service down) --
check("the session-file fallback still exists inside the helper",
      "_WT_ALIVE_TTL" in HELPER and "getmtime" in HELPER,
      "removing it would blank the column whenever the service is down — "
      "it lives on the saw_runtime=False branch, not in every caller")

# --- 3. the decision is recorded where the next agent will read it -----------
check("the docstring records WHY the runtime wins",
      ("authoritative" in WIP.lower()) or ("runtime" in WIP.lower()),
      "a prose pin: the next harmonisation must not re-add the unconditional fallback")

# --- 4. agent_id: a known session is named by its A<n> (the A82 case) -------
check("worktree_wip resolves session -> agent_id",
      '"agent_id"' in WIP and "_sid2aid" in WIP)

# --- 5. one truth: the agents' tool answers like the panel ------------------
# 2026-12-08 (fix 3435d396): the ORIGINAL pin asserted the buggy form
# `_saw_runtime = alive_sids is not None` — the flag was computed BEFORE the default,
# so a caller passing None (the panel) read "no runtime" and the mtime resurrected a
# dead session ("A1 working" forever). The INTENDED rule, now written here, is: both
# callers START at saw_runtime=True (the runtime spoke, even when it said "nobody") and
# ONLY a FAILED runtime read flips it to False. Same two lines in both callers = one truth.
check("worktrees_report applies the SAME rule (no second truth)",
      "saw_runtime=_saw_runtime" in REPORT
      and "_saw_runtime = True" in REPORT and "_saw_runtime = False" in REPORT
      and "_saw_runtime = True" in WIP and "_saw_runtime = False" in WIP,
      "git.worktrees (the tool agents call) must not answer differently from the panel: "
      "both start TRUE and only a FAILED runtime read turns the file fallback on")

failed = [i for i, ok in enumerate(results) if not ok]
print("\n%d/%d checks passed" % (len(results) - len(failed), len(results)))
sys.exit(1 if failed else 0)
