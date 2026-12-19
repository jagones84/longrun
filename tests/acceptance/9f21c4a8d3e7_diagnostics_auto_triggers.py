#!/usr/bin/env python3
"""9f21c4a8d3e7 — diagnostics auto-triggers inject a harness note into the NEXT turn

WHY: diagnostics were recorded (turn.failure / settings.diagnostic events) but
NEVER reached the model: a failing turn ends and the next turn starts with no
trace of the error in its context, so the model repeats the same mistake. The
operator asked for auto-triggers that surface the last failure as a harness
note. This test pins the contract end-to-end:
  1. record_failure publishes turn.failure AND leaves a pending note for the
     failed session, carrying the scrubbed error_type + error (no traceback in
     the note; the traceback stays in the event store).
  2. A provider/config diagnostic (settings.diagnostic path) leaves a note with
     the issue code + action, so the next turn knows WHAT to review.
  3. Cooldown: an immediate repeat of the SAME (session, error_type) within
     cooldown_secs does NOT queue a second note (no identical-injection flood,
     mirrors the I-2 inject_identical_cap intent).
  4. No-recursion: a diagnostic raised INSIDE the note-persistence path must not
     re-enter the trigger (in-flight flag) — the note is written once.
  5. Disabled (`diagnostics_auto.enabled: false`) queues nothing.
  6. Secrets never reach the note: _scrub redacts token query params.

Run: python3 tests/acceptance/9f21c4a8d3e7_diagnostics_auto_triggers.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def main():
    from longrun.core import diagnostics

    # ---- 1. turn.failure -> pending note ------------------------------------
    class _Err(Exception):
        pass

    before = len(diagnostics.pending_notes())
    try:
        raise _Err("provider URL unreachable")
    except _Err as exc:
        info = diagnostics.record_failure(exc, session="sess-A", where="chat.model")
    check("record_failure returns type", info is not None
          and info.get("type") == "_Err", info)
    notes = diagnostics.pending_notes(session="sess-A")
    check("turn.failure queues a note", len(notes) == before + 1, notes)
    note = notes[-1]
    check("note carries error_type", note.get("error_type") == "_Err", note)
    check("note carries scrubbed error", "unreachable" in str(note.get("error")), note)
    check("note has no traceback", not note.get("traceback"), note)
    check("note kind is diagnostics", note.get("kind") == "diagnostics", note)

    # ---- 2. provider/config diagnostic -> note with code+action -------------
    issue = {"code": "provider.auth_failed", "severity": "error",
             "title": "Provider auth failed", "message": "bad key",
             "source": "Model provider", "action": "models",
             "session": "sess-B"}
    diagnostics.note_from_issue(issue)
    notes_b = diagnostics.pending_notes(session="sess-B")
    check("issue queues a note", len(notes_b) == 1, notes_b)
    check("issue note names code", notes_b[0].get("code") == "provider.auth_failed",
          notes_b[0])
    check("issue note names action", notes_b[0].get("action") == "models",
          notes_b[0])

    # ---- 3. cooldown suppresses identical repeat ----------------------------
    try:
        raise _Err("provider URL unreachable")
    except _Err as exc:
        diagnostics.record_failure(exc, session="sess-A", where="chat.model")
    notes_a = diagnostics.pending_notes(session="sess-A")
    check("cooldown suppresses repeat", len(notes_a) == 1, notes_a)

    # ---- 4. no-recursion: persistence failure cannot re-trigger -------------
    # Simulate the note-persist path raising while the trigger is in flight.
    calls = {"n": 0}
    real_publish = None
    import longrun.core.events as events
    real_publish = events.publish

    def flaky_publish(kind, **fields):
        calls["n"] += 1
        if kind == "turn.failure":
            raise RuntimeError("store down")
        return real_publish(kind, **fields)

    events.publish = flaky_publish
    try:
        try:
            raise _Err("second site")
        except _Err as exc:
            info2 = diagnostics.record_failure(exc, session="sess-C", where="chat.model")
        check("record_failure survives store failure", info2 is None, info2)
        check("no re-entrant trigger", calls["n"] == 1, calls)
    finally:
        events.publish = real_publish

    # ---- 5. disabled queues nothing -----------------------------------------
    # Force the config chain off without touching config files: the module reads
    # the knob live via context_limits.get().
    from longrun.model import context_limits
    real_get = context_limits.get

    def off_get(key, default=None):
        if key == "diagnostics_auto_enabled":
            return False
        return real_get(key, default)

    context_limits.get = off_get
    try:
        try:
            raise _Err("disabled run")
        except _Err as exc:
            diagnostics.record_failure(exc, session="sess-D", where="chat.model")
        check("disabled queues nothing",
              len(diagnostics.pending_notes(session="sess-D")) == 0)
    finally:
        context_limits.get = real_get

    # ---- 6. secrets never reach the note ------------------------------------
    try:
        raise _Err("GET https://api.example.com/v1?token=abc123 failed")
    except _Err as exc:
        diagnostics.record_failure(exc, session="sess-E", where="chat.model")
    notes_e = diagnostics.pending_notes(session="sess-E")
    check("token redacted in note",
          notes_e and "abc123" not in str(notes_e[-1].get("error")), notes_e)

    print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
    sys.exit(0 if all(RESULTS) else 1)


if __name__ == "__main__":
    main()
