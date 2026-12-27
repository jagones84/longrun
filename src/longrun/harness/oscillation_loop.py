#!/usr/bin/env python3
"""Oscillation loop — stop a run alternating between two calls (ABABAB).

Source: December 2026 agent-loop reliability guidance (2026-12-27 sweep,
w13-w17): repetition detectors must separate exact repeats, per-path drift
(edit_loop / read_loop), and oscillation — A,B,A,B alternating between two
different calls, each plausible, neither making progress.

Longrun's exact-hash guards see only A,A; edit_loop/read_loop count per
PATH; prefix_score counts distinct failures over the whole trace and never
names the alternation itself. This module keeps the tail of executed call
signatures (tool + canonicalised args) and returns one note when the last
`limit` calls strictly alternate between exactly two distinct signatures.
A third distinct call breaks the run. It only ever adds a note — it never
blocks a call — and the note carries no interpolated values, so repeated
notes are byte-identical and the identical-injection suppression can work.

  observe(state, tool, args, limit=6)  -> (state, note|"")
  text()                               -> the note

The caller owns the state (one per turn). Nothing is stored here.
"""
from __future__ import annotations

import json

FORMAT = "longrun-oscillation-loop/1"
DEFAULT_LIMIT = 6


def _signature(tool, args):
    try:
        canon = json.dumps(args if isinstance(args, dict) else {},
                           sort_keys=True, default=str)
    except Exception:  # noqa: BLE001 — a signature must never break a turn
        canon = repr(args)
    return "%s|%s" % (tool, canon)


def observe(state, tool, args, limit=DEFAULT_LIMIT):
    """Record one executed call; return the note owed, if any."""
    tail = []
    if isinstance(state, dict):
        tail = list(state.get("tail") or [])
    elif isinstance(state, (list, tuple)):
        tail = list(state)
    tail.append(_signature(tool, args))
    keep = max(int(limit or DEFAULT_LIMIT), 2)
    if len(tail) > keep:
        tail = tail[-keep:]
    new_state = {"tail": tail}
    n = int(limit or DEFAULT_LIMIT)
    if n < 4 or len(tail) < n:
        return new_state, ""
    window = tail[-n:]
    if len(set(window)) != 2:
        return new_state, ""
    # Strict alternation: positions 0,2,4.. one signature, 1,3,5.. the other.
    if window[0] == window[1]:
        return new_state, ""
    for i, sig in enumerate(window):
        if sig != window[i % 2]:
            return new_state, ""
    return new_state, text()


def text():
    """The reconsider note. Byte-identical on every firing, by design."""
    return ("SYSTEM (harness) — OSCILLATION: you are alternating between the "
            "same two calls without progress. Neither call is wrong on its "
            "own; bouncing between them is the loop. Pick ONE of the two "
            "routes and carry it through with the evidence you already "
            "hold, or step back and take a different route entirely. Do "
            "not keep alternating without new evidence.")
