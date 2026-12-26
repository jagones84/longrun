#!/usr/bin/env python3
"""4a3fa9d67da9 — read loop repetition breaker per-path re-reads with varying windows

WHY: CMU/SFSU arXiv:2612.29384 (Dec 2026, via [w1]) reproduced compaction
livelock in six harnesses: rolling summaries evict files still needed, the
agent re-reads them, compaction evicts another file — 132M tokens with no
result. Two fixes broke it: externalize progress (longrun already does: the
task list survives compaction) and a hard repetition monitor on re-reads.

Longrun's existing guards key on the EXACT call hash (`_call_h`): verbatim
re-runs of a failed call are blocked (JAG-183) and verbatim successful
repeats with a byte-identical observation are blocked past
`repeat_success_cap` (agent.py:9727). A re-read with a VARYING window
(different start_line/end_line/max_bytes) changes the hash every time, so
neither guard fires — yet not one new fact arrives. There was no per-path
read counter at all (grep: no `read_loop`/`read_counts` in src/longrun).

This pin requires `longrun.harness.read_loop`: per-path read counting that
returns a reconsider note at the limit, resets a path's count when the file
is written (a re-read after an edit is legitimate), and ignores non-read
tools. And the turn loop must call it beside `edit_loop`.

Run: python3 tests/acceptance/4a3fa9d67da9_read_loop_repetition_breaker_per_path_re_reads_with_varying_windows.py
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
    from longrun.harness import read_loop as rl
    have = True
except Exception as exc:  # noqa: BLE001
    rl, have = None, False
    check("read_loop module imports", False, repr(exc))

if have:
    counts, notes = {}, []
    # Varying windows of the SAME path: different args, same file.
    for win in ({"path": "src/x.py", "start_line": 1, "end_line": 50},
                {"path": "src/x.py", "start_line": 51, "end_line": 100},
                {"path": "src/x.py", "max_bytes": 200}):
        counts, note = rl.observe(counts, "fs.read", win)
        notes.append(note)
    check("varying-window re-reads of one path note at the limit",
          bool(notes[-1]) and "READ LOOP" in notes[-1], repr(notes))
    check("no note before the limit", not any(notes[:-1]), repr(notes))
    # 2026-12-27: the note carries no interpolated count (byte-identical
    # across repeats so I-2 can suppress it; pin 5cc3409581e6).
    check("note names the path and no interpolated count",
          "src/x.py" in notes[-1] and "3 times" not in notes[-1], notes[-1])

    # A write to the path resets its count: re-reading after an edit is work.
    counts, note = rl.observe(counts, "fs.edit", {"path": "src/x.py"})
    counts, note2 = rl.observe(counts, "fs.read", {"path": "src/x.py"})
    check("a write resets the path's read count", not note2, repr(note2))

    # Other tools and other paths never feed this counter.
    counts, note = rl.observe(counts, "grep.search", {"pattern": "x"})
    counts, note = rl.observe(counts, "fs.read", {"path": "src/y.py"})
    check("non-reads and other paths stay silent", not note, repr(note))

    # The turn loop calls it beside edit_loop (one note path, never blocks).
    src = open(os.path.join(REPO, "src/longrun/agent/agent.py"),
               encoding="utf-8").read()
    check("turn loop observes read_loop", "read_loop as _rl" in src)
    check("read note rides the observation note",
          "_read_note" in src and "_loop_note" in src)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
