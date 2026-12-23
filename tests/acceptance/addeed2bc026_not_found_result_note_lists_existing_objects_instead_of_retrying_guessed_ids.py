#!/usr/bin/env python3
"""addeed2bc026 — a not_found result gets a LIST note, not a retry note.

WHY: measured 2026-12-22 in session muse-f (A51): job.get on a nonexistent
id returned the code=not_found envelope (architect.py _not_found) with
CORRECT arguments, but agent.py attached the generic failure note ("fix the
arguments and call the tool again"). The model obeyed literally and invented
J990 -> J996 -> J997, probing ids that cannot exist, until the failed_repeat
cap stopped it. The object does not exist; retrying with another guessed id
is the one wrong move. The note must say so and point at the list tool.

Contract:
  A) a not_found envelope (code == "not_found", or failure.code, or a
     "not found" error/message) is detected at the note-selection site.
  B) its note does NOT contain "fix the arguments and call the tool again".
  C) its note says the id does not exist, forbids guessed/incremented ids,
     and names the list tool (job.list / sessions.list / agent.list).
  D) the generic failure note still exists for other failures, and the
     failed_repeat streak still advances for not_found (cap not weakened).

Run: python3 tests/acceptance/addeed2bc026_not_found_result_note_lists_existing_objects_instead_of_retrying_guessed_ids.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def src(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


agent = src("src", "longrun", "agent", "agent.py")

check("A0 note-selection site found",
      "elif _tool_failed and not _gate_only and not _benign_exit:" in agent)
check("A1 not_found detection helper exists",
      "def _is_not_found_result(sub):" in agent
      and "def _not_found_note(tool, sub, obs):" in agent)
check("D0 generic failure note still present for other failures",
      "fix the arguments and call the " in agent)
check("D1 failed_repeat streak still advances (cap not weakened)",
      "_advance_tool_failure_streak(" in agent
      and "_fail_streak_tool = (tool if _tool_failed and not _gate_only else None)" in agent)

# Functional: the helper's note for each envelope shape.
try:
    from longrun.agent.agent import _is_not_found_result, _not_found_note
    _imp = None
except Exception as e:  # noqa: BLE001
    _imp = e
check("A2 helpers import", _imp is None, _imp)

if _imp is None:
    env = {"ok": False, "exit_code": 1, "code": "not_found",
           "subject": "J990", "error": "job not found: J990"}
    check("A3 code=not_found detected", _is_not_found_result(env) is True)
    check("A4 failure.code shape detected",
          _is_not_found_result({"failure": {"code": "not_found",
                                            "message": "job not found: J7"}}) is True)
    check("A5 plain not-found error detected",
          _is_not_found_result({"ok": False, "error": "session not found: x"}) is True)
    check("A6 unrelated failure not detected",
          _is_not_found_result({"ok": False, "error": "bad arguments"}) is False)
    note = _not_found_note("job.get", env, "job not found: J990")
    check("B not_found note lacks the retry wording",
          "fix the arguments and call the tool again" not in note, note[:200])
    check("C1 note says the id does not exist / do not guess",
          "does not exist" in note and "incremented" in note, note[:200])
    check("C2 note names job.list for job.get", "job.list" in note, note[:200])
    check("C3 note names sessions.list / agent.list",
          "sessions.list" in _not_found_note("sessions.read", env, "x")
          and "agent.list" in _not_found_note("agent.get", env, "x"))
    check("C4 note allows answering directly for a probe",
          "probe" in note, note[:200])

print("\naddeed2bc026: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
