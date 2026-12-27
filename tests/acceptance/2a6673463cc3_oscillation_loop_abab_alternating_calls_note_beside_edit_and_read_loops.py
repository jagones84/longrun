#!/usr/bin/env python3
"""2a6673463cc3 — oscillation loop: ABAB alternating calls note beside edit/read loops

WHY: December 2026 harness-loop guidance (w13-w17 of the 2026-12-27 sweep)
names three repetition shapes a loop guard must separate: exact repeats,
per-path drift (edit_loop / read_loop, already landed), and OSCILLATION —
A,B,A,B alternating between two different calls, each plausible, neither
making progress. Longrun had no detector for the third shape: grep for
oscillat in src/longrun/agent found only an unrelated optimizer comment.
`prefix_score` counts DISTINCT failures over the whole trace; it never
names the A/B alternation itself, and it fires only on failing prefixes.

This pin requires `longrun.harness.oscillation_loop`: a pure, stateful
observer shaped like edit_loop/read_loop — `observe(state, tool, args)`
returns `(state, note|"")`, emitting a byte-identical OSCILLATION note
(no interpolated count, so the identical-injection suppression can work)
when the last `limit` executed calls strictly alternate between exactly
two distinct call signatures. A different call breaks the run; a verbatim
repeat (A,A) is the exact-hash guards' job, not this one's. And the turn
loop must call it beside edit_loop/read_loop, fail-open, appending the
note to the observation — a note, never a block.

Run: python3 tests/acceptance/2a6673463cc3_oscillation_loop_abab_alternating_calls_note_beside_edit_and_read_loops.py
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


try:
    from longrun.harness import oscillation_loop as ol
    have = True
except Exception as exc:  # noqa: BLE001
    ol, have = None, False
    check("oscillation_loop module imports", False, repr(exc))

if have:
    A = ("fs.read", {"path": "src/x.py"})
    B = ("grep.search", {"pattern": "needle"})

    state, notes = None, []
    for tool, args in (A, B, A, B, A, B):
        state, note = ol.observe(state, tool, args)
        notes.append(note)
    check("ABABAB alternating calls note at the limit",
          bool(notes[-1]) and "OSCILLATION" in notes[-1], repr(notes))
    check("no note before the limit (A,B,A)", not any(notes[:5]), repr(notes))
    # byte-identical: the note at the 6th call equals the note at an 8th
    state2, note8 = state, ""
    for tool, args in (A, B):
        state2, note8 = ol.observe(state2, tool, args)
    check("repeated oscillation notes are byte-identical",
          bool(note8) and note8 == notes[-1], repr((notes[-1], note8)))

    # A verbatim repeat is not oscillation (exact-hash guards own it).
    state, notes = None, []
    for _ in range(6):
        state, note = ol.observe(state, "fs.read", {"path": "src/x.py"})
        notes.append(note)
    check("AAAAAA verbatim repeats stay silent here", not any(notes), repr(notes))

    # A third distinct call breaks the alternation.
    state, notes = None, []
    for tool, args in (A, B, A, ("fs.edit", {"path": "src/x.py"}), B, A):
        state, note = ol.observe(state, tool, args)
        notes.append(note)
    check("a third call breaks the ABAB run", not any(notes), repr(notes))

    # Ordinary varied work never fires.
    state, notes = None, []
    for i in range(8):
        state, note = ol.observe(state, "grep.search", {"pattern": "p%d" % i})
        notes.append(note)
    check("eight distinct calls stay silent", not any(notes), repr(notes))

    # The turn loop observes it beside edit_loop/read_loop, fail-open.
    src = open(os.path.join(REPO, "src/longrun/agent/agent.py"),
               encoding="utf-8").read()
    check("turn loop observes oscillation_loop", "oscillation_loop as _ol" in src)
    check("oscillation note rides the observation note",
          "_osc_note" in src and "_loop_note" in src and "_read_note" in src)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
