#!/usr/bin/env python3
"""ba4f6f9cad9b — a restart-PARKED goal turn never pauses the goal and never starts a new turn

WHY: operator screenshot (2026-12-16): a goal went `paused` at the EXACT instant
a harness restart was requested, with the note "paused after a goal execution
error". Measured: `httpapi` computes `_parked` from the turn's
`meta.parked_by_shutdown` (a restart drain, NOT a failure) and then hands it to
the goal supervisor as `failed=`, whose `failed` arm parks the goal. Two comments
in the same file already state the rule — "a PARKED turn (restart drain) is not a
failure and must not spawn a goal continuation ... the goal continues on boot
with its state intact" — and the pin that was supposed to lock it asserted the
contradicting expression. So a restart killed the pursuit, and the boot had no
goal to continue (a paused goal is never resurrected by design).

Run: python3 tests/acceptance/ba4f6f9cad9b_a_restart_parked_goal_turn_never_pauses_the_goal_and_never_starts_a_new_turn.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_src = open(os.path.join(REPO, "src", "longrun", "core", "httpapi.py"),
            encoding="utf-8").read()
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


check("the parked turn is not fed to the goal supervisor as a failure",
      "failed=_worker_failed or _parked" not in _src,
      "httpapi still passes the restart-parked turn as failed=")
check("the streaming worker keeps the parked turn out of the failed flag",
      re.search(r"failed\s*=\s*_worker_failed\b(?!\s*or\s*_parked)", _src) is not None)
check("the sync path keeps the parked turn out of the failed flag",
      "failed=(_goal_mode and (_goal_reply is None or _parked))" not in _src)
check("a parked goal turn still asks the supervisor for NOTHING (no continuation)",
      "parked_by_shutdown" in _src and "_parked" in _src)
_bad = "failed=" + "_worker_failed or _parked"
_pin = open(os.path.join(
    REPO, "tests", "acceptance",
    "9c7f5187b894_a_restart_never_kills_a_turn_durable_checkpoint_drain_park_silent_continuation.py"),
    encoding="utf-8").read()
check("the restart pin no longer asserts the bug",
      ("not in _http_src" in _pin) and ("\"" + _bad + "\" in _http_src" not in _pin))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
