#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a restart-PARKED goal turn never pauses the goal) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""ba4f6f9cad9b — a restart-PARKED goal turn never pauses the goal

WHY: operator screenshot (2026-12-16): a goal went `paused` at the EXACT instant
a harness restart was requested, with the note "paused after a goal execution
error". Measured: `httpapi` computed `_parked` from the turn's
`meta.parked_by_shutdown` (a restart drain, NOT a failure) and handed it to the
goal supervisor as `failed=`, whose `failed` arm parked the goal. Two comments in
the same file already stated the rule — "a PARKED turn (restart drain) is not a
failure ... the goal continues on boot with its state intact" — and the pin that
was supposed to lock it asserted the contradicting expression. A restart killed
the pursuit, and the boot had no goal to continue (a paused goal is never
resurrected by design).

The rule now lives in ONE place: `_continue_goal_after_turn` returns
`{continue: False, reason: 'parked'}` and touches nothing.

Run: python3 tests/acceptance/ba4f6f9cad9b_a_restart_parked_goal_turn_never_pauses_the_goal_and_never_starts_a_new_turn.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="goal-parked-turn-")
for _key in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "GOALS_DIR",
             "GRAPH_DIR", "RUNS_DIR", "EDITS_DIR", "THREADS_DIR", "COSTS_DIR"):
    os.environ["LONGRUN_" + _key] = os.path.join(TMP, _key.lower())
    os.makedirs(os.environ["LONGRUN_" + _key], exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import httpapi as H  # noqa: E402
from longrun.plan import goal as G  # noqa: E402
from longrun.plan import taskgraph as TG  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


SID = "goal-parked-turn-test"
G.start(SID, "pursue the work across a restart")
_graph = TG.ensure(SID, session_id=SID, goal="pursue the work across a restart")
TG.add_node(_graph, "First step")
TG.save(_graph)

started = []
_real_start = H.start_goal_turn
try:
    H.start_goal_turn = lambda *a, **k: (started.append(a) or "unexpected-turn")
    _dec = H._continue_goal_after_turn(
        {"id": SID}, True,
        result={"meta": {"parked_by_shutdown": True, "reason": "parked"}},
        failed=True)
finally:
    H.start_goal_turn = _real_start

_rec = G.load(SID) or {}
check("a parked goal turn reports 'parked' and asks for no continuation",
      _dec.get("continue") is False and _dec.get("reason") == "parked", _dec)
check("the goal stays ACTIVE across the restart drain (never paused)",
      _rec.get("status") == "active", _rec.get("status"))
check("no automatic goal turn is started by the parked teardown",
      not started, started)

# The same call WITHOUT the parked marker keeps the failure semantics: a real
# execution error must still be able to stop the loop.
_still_fails = H._continue_goal_after_turn(
    {"id": SID}, True, result={"meta": {"reason": "error"}}, failed=True)
check("a genuine execution failure is NOT swallowed by the parked guard",
      _still_fails.get("reason") in ("error", "execution_error"), _still_fails)

# The guard is single-homed inside the supervisor, never re-derived at a call site.
_src = open(os.path.join(REPO, "src", "longrun", "core", "httpapi.py"),
            encoding="utf-8").read()
_bad = "failed=" + "_worker_failed or _parked"
check("no call site feeds a parked turn to the supervisor as failed",
      _bad not in _src)
check("the parked guard lives inside _continue_goal_after_turn",
      'if meta.get("parked_by_shutdown"):' in _src
      and '{"continue": False, "reason": "parked"}' in _src)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
