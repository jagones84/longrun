#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (repeat notes are byte identical across repeats so the) — pins wording/structure/call-shape in agent; drift reddens it with the behaviour intact
"""5cc3409581e6 — repeat notes are byte identical across repeats so the
identical injection bound suppresses them, and a reread with no new lines
is not progress.

WHY (measured 2026-12-27, session architect log tail): YOU ARE STUCK x17,
CALL BLOCKED x19, READ LOOP x13 in one stretch. Every repeat note
interpolated its count (`repeat #N`, `refused N times`, `failed N times`,
`read N times`, `failed N times in a row`), so no two copies were
byte-identical and the I-2 bound (`inject_repeat_decision`, keyed on
(kind, text)) could never suppress them — the 2026-12-18 196-nudge chain
in miniature. The model ignored an endless stream of ever-new nudges
until fact_free_rounds stopped the turn mid-thought (no_progress).

And a varying-window fs.read changes its call hash every round, so
`_progress_hashes.add(_call_h)` fired even when every significant line
was already seen for that path — the fact-free counter saw "progress"
in a pure reread loop, delaying the stop and burning budget first.

Fix pinned here:
  A  every repeat/read-loop note is byte-identical across repeat counts
     (same tool/error/recorded text) — no count interpolation anywhere.
  B  I-2 therefore suppresses the second identical nudge at cap=1.
  C  read_loop.observe notes at counts 3 and 6 are byte-identical and
     still name the path; a write still resets the count.
  D  the turn loop does not record progress for an fs.read whose
     significant lines are all already seen for that path (source gate:
     the no-new-lines predicate is computed before _progress_hashes.add
     and gates it).

Run: python3 tests/acceptance/5cc3409581e6_*.py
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


from longrun.agent import agent as A  # noqa: E402
from longrun.harness import read_loop as rl  # noqa: E402

# ---- A) notes carry no interpolated count -----------------------------------
check("A1 failed-block note identical at repeat 1 and 7",
      A._repeat_block_note("job.create", "exit=126 not a coordinator", 1, [])
      == A._repeat_block_note("job.create", "exit=126 not a coordinator", 7, []))
check("A2 successful-block note identical at repeat 1 and 7",
      A._repeat_success_block_note("agent.list", 1, [])
      == A._repeat_success_block_note("agent.list", 7, []))
check("A3 success warn note identical at repeat 3 and 9",
      A._repeat_warn_note("agent.list", 3) == A._repeat_warn_note("agent.list", 9))
check("A4 failed warn note identical at repeat 2 and 8 (same recorded failure)",
      A._repeat_fail_warn_note("job.create", 2, "exit=126 exact cause")
      == A._repeat_fail_warn_note("job.create", 8, "exit=126 exact cause"))
check("A5 stuck note identical at fail streak 2 and 5 (same observation)",
      A._stuck_note("shell.exec", "exit=1 boom", 2, 1, [])
      == A._stuck_note("shell.exec", "exit=1 boom", 5, 1, []))
check("A6 cached note identical at repeat 1 and 4 (same cached body)",
      A._repeat_cached_note("fs.read", 1, "cached body lines here", [])
      == A._repeat_cached_note("fs.read", 4, "cached body lines here", []))

# ---- B) I-2 can now suppress the repeat --------------------------------------
_seen = {}
_n1 = A._repeat_success_block_note("agent.list", 1, [])
_n2 = A._repeat_success_block_note("agent.list", 2, [])
_first = A.inject_repeat_decision("nudge", _n1, _seen, 1)
_second = A.inject_repeat_decision("nudge", _n2, _seen, 1)
check("B1 first nudge passes, byte-identical second is suppressed at cap=1",
      _first is False and _second is True, (_first, _second))

# ---- C) read_loop note: identical, still names the path, write resets -------
counts, notes = {}, []
for _i in range(6):
    counts, note = rl.observe(counts, "fs.read", {"path": "src/x.py"})
    if note:
        notes.append(note)
check("C1 read_loop notes fire at 3 and 6 and are byte-identical",
      len(notes) == 2 and notes[0] == notes[1], repr(notes))
check("C2 read_loop note still names the path", "src/x.py" in (notes[-1] if notes else ""))
counts, _n = rl.observe(counts, "fs.edit", {"path": "src/x.py"})
counts, note2 = rl.observe(counts, "fs.read", {"path": "src/x.py"})
check("C3 a write still resets the path count", not note2, repr(note2))

# ---- D) a reread with no new significant lines is not progress ---------------
SRC = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
           encoding="utf-8").read()
_pred = SRC.find("_reread_no_new_lines")
_add = SRC.find("_progress_hashes.add(_call_h)")
check("D1 the no-new-lines predicate exists before the progress add",
      0 <= _pred < _add, (_pred, _add))
_seg = SRC[_pred:_add] if _pred >= 0 else ""
check("D2 the predicate gates the progress add (not _same_obs alone)",
      "_no_new_fact = _same_obs or _reread_no_new_lines" in _seg
      and "if not _no_new_fact:" in _seg, _seg[:300])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
