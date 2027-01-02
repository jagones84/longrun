#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (clearing a session with a turn in flight is refused (409).) — pins wording/structure/call-shape in core, src/longrun/core; drift reddens it with the behaviour intact
"""5cea49493f92 — clearing a session with a turn in flight is refused (409).

Measured 2026-12-20 (diagnosis of session `architect`): the operator cleared
a session while its turn was still running and the transcript "came back".
The mechanism is exact: `POST /api/sessions/<id>/clear` wiped the stored
session, but the RUNNING turn holds its own in-memory copy of the transcript
and writes it back at its final save — a resurrection, not a failed clear.

The rename endpoint already protects its live field against the same race
(`stores.live_fields_changed`, 2026-12-07). A clear cannot be field-merged —
the whole transcript is the field — so the endpoint refuses while a turn is
in flight, with the same liveness oracle the rest of the API uses
(`events.turn_active`):

  A  the clear branch consults `events.turn_active(sid)` BEFORE clearing
  B  the refusal is a 409 naming the in-flight turn
  C  an idle session still clears (the guard is not a blanket refusal)
  D  the WebUI reset path surfaces a refusal instead of pretending success

Deterministic: source-level, no model, no network, no server.
Run: python3 tests/acceptance/5cea49493f92_clearing_a_session_with_a_turn_in_flight_is_refused_409_so_the_running_turn_cannot_resurrect_the_cleared_transcript.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


HTTPAPI = _read("src", "longrun", "core", "httpapi.py")
ACTIONS = _read("webui", "assets", "app", "10-session-actions.js")

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: %s" % (detail,)) if detail else ""))


# The clear branch, isolated: from its route test to the rename branch.
_i = HTTPAPI.index('path.endswith("/clear")')
_j = HTTPAPI.index('path.endswith("/rename")', _i)
SEG = HTTPAPI[_i:_j]

check("A1 the clear branch checks turn liveness via events.turn_active",
      "events.turn_active(sid)" in SEG)
check("A2 the liveness check runs BEFORE clear_session is called",
      "events.turn_active(sid)" in SEG and "clear_session(sid)" in SEG
      and SEG.index("events.turn_active(sid)") < SEG.index("clear_session(sid)"))
check("B1 the refusal is a 409", "409" in SEG)
check("B2 the refusal names the cause (a turn in flight)",
      "turn in flight" in SEG)
check("C1 the success path still clears and answers ok",
      "clear_session(sid)" in SEG and '"cleared": sid' in SEG)
check("D1 the WebUI reset path surfaces an endpoint refusal as an error toast",
      'r.error || r.ok === false' in ACTIONS and '"reset: "' in ACTIONS)

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
